"""
Library import endpoints for scanning and importing existing media files. They read and move
files at any server path, so every route needs system.admin.
"""

from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks
from fastapi.concurrency import run_in_threadpool
from typing import List, Optional
from pydantic import BaseModel, Field
import asyncpg
import os
import shutil
from datetime import datetime

from app.db import ConnectionLease, get_db, get_lease, get_pool, get_statement_db
from app.api.v1.endpoints.auth import require_permission
from app.schemas.user import User
from app.services.library_scanner import LibraryScanner
from app.services.media_matcher import MediaMatcher
from app.services.file_manager import FileManager
from app.services.metadata.tmdb import tmdb_service
from app.db.repositories.movie import MovieRepository
from app.db.repositories.show import ShowRepository
from app.services import (
    anime_sync,
    episode_matching,
    extras_detection,
    extras_sources,
    library_import_jobs,
    library_paths,
    media_extras,
    media_files,
    media_status,
    media_types,
    music_import,
    naming_tokens,
    show_sync,
)
from pathlib import Path
from app.schemas.movie import Movie
from app.schemas.show import Show
from app.schemas.anime import Anime

router = APIRouter()


class ScanRequest(BaseModel):
    """Request to scan a directory for media files."""

    directory_path: str = Field(..., description="Path to directory to scan")
    media_type: str = Field(..., description="Media type: movie, show, or anime")
    recursive: bool = Field(True, description="Scan subdirectories recursively")
    skip_samples: bool = Field(True, description="Skip sample and trailer files")


class ImportRequest(BaseModel):
    """Request to import scanned files into library."""

    scanned_files: List[dict] = Field(..., description="List of scanned file metadata")
    media_type: str = Field(..., description="Media type: movie, show, or anime")
    root_folder_path: str = Field(..., description="Destination root folder for organized files")
    copy_mode: str = Field("move", description="File operation: move or copy")
    media_profile_id: Optional[int] = Field(None, description="Media profile ID for naming conventions")
    monitored: bool = Field(True, description="Monitor imported media")


class ScanResponse(BaseModel):
    """Response from directory scan."""

    scanned_count: int
    matched_count: int
    unmatched_count: int
    matched_files: List[dict]
    unmatched_files: List[dict]


class ImportResponse(BaseModel):
    """Response from import operation."""

    success_count: int
    failed_count: int
    imported_items: List[dict]
    failed_items: List[dict]


@router.post("/scan", response_model=ScanResponse)
async def scan_directory(
    scan_request: ScanRequest,
    current_user: User = Depends(require_permission("system.admin")),
):
    """
    Scan a directory for media files and match them to metadata.
    """
    # Validate media type
    if scan_request.media_type not in ["movie", "show", "anime"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid media_type. Must be 'movie', 'show', or 'anime'"
        )

    # Validate directory exists
    if not os.path.exists(scan_request.directory_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Directory not found: {scan_request.directory_path}"
        )

    try:
        # Initialize services
        scanner = LibraryScanner()
        matcher = MediaMatcher()

        # Scan directory
        # The scan reads the disk and probes every file, so it runs off the event loop.
        scanned_files = await run_in_threadpool(
            scanner.scan_directory,
            directory_path=scan_request.directory_path,
            media_type=scan_request.media_type,
            recursive=scan_request.recursive,
            skip_samples=scan_request.skip_samples,
        )

        # Match files to metadata
        match_results = await matcher.batch_match_files(scanned_files=scanned_files, similarity_threshold=0.7)

        return ScanResponse(
            scanned_count=len(scanned_files),
            matched_count=len(match_results["matched"]),
            unmatched_count=len(match_results["unmatched"]),
            matched_files=match_results["matched"],
            unmatched_files=match_results["unmatched"],
        )

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error scanning directory: {str(e)}"
        )


@router.post("/import", response_model=ImportResponse)
async def import_files(
    import_request: ImportRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(require_permission("system.admin")),
    lease: ConnectionLease = Depends(get_lease),
):
    """
    Import matched files into library.
    Adds to database and organizes files according to naming conventions.
    """
    conn = lease.conn
    # Validate media type
    if import_request.media_type not in ["movie", "show", "anime"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid media_type")

    # Validate copy mode
    if import_request.copy_mode not in ["move", "copy"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid copy_mode. Must be 'move' or 'copy'"
        )

    # Validate root folder
    if not os.path.exists(import_request.root_folder_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Root folder not found: {import_request.root_folder_path}"
        )

    imported_items = []
    failed_items = []
    placedSources = []

    try:
        file_manager = FileManager()
        fetched = await _prefetchSeries(lease, import_request.media_type, import_request.scanned_files)
        conn = lease.conn

        syncedAhead = media_status.seriesSyncedAhead.set(True)
        for matched_file in import_request.scanned_files:
            try:
                async with conn.transaction():
                    # Import based on media type. organize_file raises when a move or copy
                    # fails, which rolls back this file's rows and records it as failed.
                    if import_request.media_type == "movie":
                        result = await _import_movie(
                            conn=conn,
                            matched_file=matched_file,
                            root_folder_path=import_request.root_folder_path,
                            copy_mode=import_request.copy_mode,
                            monitored=import_request.monitored,
                            media_profile_id=import_request.media_profile_id,
                            file_manager=file_manager,
                        )
                    elif import_request.media_type == "show":
                        result = await _import_show(
                            conn=conn,
                            matched_file=matched_file,
                            root_folder_path=import_request.root_folder_path,
                            copy_mode=import_request.copy_mode,
                            monitored=import_request.monitored,
                            media_profile_id=import_request.media_profile_id,
                            file_manager=file_manager,
                            fetched=fetched,
                            batchNames=[
                                (other.get("scanned_file") or {}).get("file_name")
                                or os.path.basename((other.get("scanned_file") or {}).get("file_path") or "")
                                for other in import_request.scanned_files
                            ],
                        )
                    elif import_request.media_type == "anime":
                        result = await _import_anime(
                            conn=conn,
                            matched_file=matched_file,
                            root_folder_path=import_request.root_folder_path,
                            copy_mode=import_request.copy_mode,
                            monitored=import_request.monitored,
                            media_profile_id=import_request.media_profile_id,
                            file_manager=file_manager,
                            fetched=fetched,
                        )

                imported_items.append(result)
                placedSources.append((result["id"], matched_file.get("scanned_file", {}).get("file_path")))

            except Exception as e:
                failed_items.append({"file": matched_file.get("scanned_file", {}).get("file_path"), "error": str(e)})
        media_status.seriesSyncedAhead.reset(syncedAhead)

        # Evaluate on_import transcoding rules against each adopted file. Rules are split
        # by trigger so a library import can be transcoded on different terms than a fresh
        # download, or left alone entirely.
        if imported_items:
            try:
                from app.tasks.transcoding import check_and_apply_transcoding_rules

                for item in imported_items:
                    if item.get("id") and item.get("file_path"):
                        check_and_apply_transcoding_rules.delay(
                            item["id"], import_request.media_type, item["file_path"], "on_import"
                        )
            except Exception as e:
                print(f"Could not queue transcoding rule check: {e}")
        # Extras copies can be large, so they run on single pool statements with no connection held.
        await lease.release()
        await _carryExtras(await get_pool(), import_request.media_type, placedSources, import_request.copy_mode)
        for item in imported_items:
            media_files.queueFileProbe(item.get("file_path"), import_request.media_type, item.get("id"))
        for itemId in sorted({item.get("id") for item in imported_items if item.get("id")}):
            media_extras.queueIndex(import_request.media_type, itemId)

        return ImportResponse(
            success_count=len(imported_items),
            failed_count=len(failed_items),
            imported_items=imported_items,
            failed_items=failed_items,
        )

    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error importing files: {str(e)}"
        )


async def _prefetchSeries(lease: ConnectionLease, mediaType: str, scannedFiles: List[dict]) -> dict:
    """
    The provider answers for the shows or anime an import is about to create, fetched before any
    file's transaction opens and with the request's connection back in the pool, so no transaction
    waits on TMDB or AniList. Keys are the TMDB or AniList ids the matched files carry. A series
    already in the library is synced here instead when a file names an episode it has no row for
    and its last sync is old, so the files' transactions find the rows and sync nothing.
    """
    if mediaType == "show":
        idKey, table, fetch, sync = "tmdb_id", "shows", show_sync.fetchOutcome, show_sync
    elif mediaType == "anime":
        idKey, table, fetch, sync = "anilist_id", "anime", anime_sync.scheduleOutcome, anime_sync
    else:
        return {}
    wanted: List = []
    pairsOf: dict = {}
    for matched in scannedFiles:
        scanned = matched.get("scanned_file", {})
        externalId = matched.get(idKey) or matched.get("id")
        if scanned.get("file_path") and scanned.get("episode") is not None and externalId:
            if externalId not in wanted:
                wanted.append(externalId)
            pairsOf.setdefault(externalId, []).append((_fileSeason(mediaType, scanned), scanned.get("episode")))
    if not wanted:
        return {}
    try:
        rows = await lease.conn.fetch(f"SELECT id, {idKey} FROM {table} WHERE {idKey} = ANY($1)", wanted)
    except Exception:
        # Ids of an unexpected type are left to each file's import, which records the failure.
        return {}
    known = {row[idKey]: row["id"] for row in rows}
    outcomes = {}
    async with lease.released() as pool:
        for externalId in wanted:
            if externalId not in known:
                outcomes[externalId] = await fetch(externalId)
            else:
                try:
                    await sync.ensureEpisodeRows(pool, known[externalId], pairsOf[externalId])
                except Exception as e:
                    # Each file's import checks its rows again and records any failure.
                    print(f"Could not sync series {known[externalId]} before the import. {e}")
    return outcomes


def _placeFile(file_manager: FileManager, source_path: str, destination_path: str, copy_mode: str) -> None:
    """
    Move or copy an imported file to its library path, with the subtitle files that share its
    name. A different file already at the library path is never replaced, so two sources that
    name the same title cannot overwrite each other. A copy takes as long as the file is large, so
    it runs in a worker thread.
    """
    if os.path.exists(destination_path) and not os.path.samefile(source_path, destination_path):
        raise FileExistsError(f"A different file is already at {destination_path}")
    operation = "move" if copy_mode == "move" else "copy"
    sidecars = media_files.sidecarPaths(source_path)
    file_manager.organize_file(source_path=source_path, destination_path=destination_path, operation=operation)
    sourceStem, destinationStem = os.path.splitext(source_path)[0], os.path.splitext(destination_path)[0]
    for sidecar in sidecars:
        target = destinationStem + sidecar[len(sourceStem) :]
        if os.path.exists(target):
            continue
        try:
            file_manager.organize_file(source_path=sidecar, destination_path=target, operation=operation)
        except OSError as e:
            print(f"Could not bring the subtitle {sidecar} along. {e}")


def _sourceItemFolder(media_type: str, source_path: str) -> str:
    """The folder an imported file's title sat in, the folder above a season folder for a series."""
    folder = os.path.dirname(source_path)
    if media_type != "movie" and extras_detection.seasonOfFolder(os.path.basename(folder)) is not None:
        return os.path.dirname(folder)
    return folder


async def _carryExtras(conn, media_type: str, placed: List[tuple], copy_mode: str) -> None:
    """
    Bring the extras of each imported title's source folder into its library folder. placed holds
    the item id and source path of every imported file. A source folder that held files of more
    than one title is skipped, since its extras cannot be told apart.
    """
    foldersOf: dict = {}
    for itemId, source_path in placed:
        foldersOf.setdefault(_sourceItemFolder(media_type, source_path), {}).setdefault(itemId, []).append(source_path)
    for folder, items in foldersOf.items():
        if len(items) != 1:
            continue
        ((itemId, sources),) = items.items()
        try:
            await extras_sources.carryExtras(conn, media_type, itemId, folder, sources, copy_mode == "move")
        except Exception as e:
            print(f"Could not bring the extras of {folder} along. {e}")


async def _resolve_movie_dest(conn, matched_file, tmdb_id, media_profile_id, source_path, root_folder_path):
    """Build the destination path for an imported movie via the naming token engine."""
    prof = None
    if media_profile_id:
        prof = await conn.fetchrow(
            "SELECT movie_naming_format, movie_folder_format, illegal_char_replacement, "
            "colon_replacement FROM media_profiles WHERE id = $1",
            media_profile_id,
        )
    naming = naming_tokens.namingFormat(prof, "movie_naming_format")
    folder = naming_tokens.namingFormat(prof, "movie_folder_format")
    illegal = naming_tokens.namingFormat(prof, "illegal_char_replacement")
    colon = naming_tokens.namingFormat(prof, "colon_replacement")
    row = {
        "title": matched_file.get("title"),
        "release_date": matched_file.get("release_date"),
        "tmdb_id": tmdb_id,
        "imdb_id": matched_file.get("imdb_id"),
    }
    ctx = await naming_tokens.buildContext(naming_tokens.build_movie_context, row, source_path, Path(source_path).name)
    folder_name = naming_tokens.render(folder, ctx, illegal_replacement=illegal, colon_replacement=colon)
    filename = naming_tokens.render(
        naming,
        ctx,
        illegal_replacement=illegal,
        colon_replacement=colon,
        extension=Path(source_path).suffix,
    )
    return os.path.join(root_folder_path, folder_name, filename)


async def _import_movie(
    conn: asyncpg.Connection,
    matched_file: dict,
    root_folder_path: str,
    copy_mode: str,
    monitored: bool,
    media_profile_id: Optional[int],
    file_manager: FileManager,
) -> dict:
    """Import a single movie file."""
    scanned_file = matched_file.get("scanned_file", {})
    source_path = scanned_file.get("file_path")

    # Check if movie already exists by TMDB ID. The matcher normalizes the id to
    # tmdb_id, so read that first and fall back to the raw id.
    tmdb_id = matched_file.get("tmdb_id") or matched_file.get("id")
    existing = await conn.fetchrow("SELECT id, file_path FROM movies WHERE tmdb_id = $1", tmdb_id)

    if existing:
        # Update existing movie with file info
        movie_id = existing["id"]

        # Organize file
        destination_path = await _resolve_movie_dest(
            conn, matched_file, tmdb_id, media_profile_id, source_path, root_folder_path
        )

        # Organize file (move or copy)
        await run_in_threadpool(_placeFile, file_manager, source_path, destination_path, copy_mode)

        # Update database
        await conn.execute(
            """
            UPDATE movies
            SET file_path = $1, file_size = $2, quality_detected = $3,
                has_file = TRUE, status = 'completed', updated_at = NOW()
            WHERE id = $4
            """,
            destination_path,
            scanned_file.get("file_size"),
            scanned_file.get("quality"),
            movie_id,
        )

    else:
        # The matcher hands back the TMDB payload as it came, so it goes through the same
        # parser as a movie added from search. The file path is set once the file is organized.
        row = await MovieRepository(conn).create(
            {
                **tmdb_service.parse_movie_data(matched_file),
                "tmdb_id": tmdb_id,
                "monitored": monitored,
                "media_profile_id": media_profile_id,
                "has_file": True,
                "file_path": source_path,
                "file_size": scanned_file.get("file_size"),
                "quality_detected": scanned_file.get("quality"),
                "status": "completed",
            }
        )

        movie_id = row.id

        # Organize file
        destination_path = await _resolve_movie_dest(
            conn, matched_file, tmdb_id, media_profile_id, source_path, root_folder_path
        )

        await run_in_threadpool(_placeFile, file_manager, source_path, destination_path, copy_mode)

        # Update file path
        await conn.execute("UPDATE movies SET file_path = $1 WHERE id = $2", destination_path, movie_id)

    return {"id": movie_id, "title": matched_file.get("title"), "file_path": destination_path}


async def _recordEpisodeFile(conn, mediaType: str, seriesId: int, scannedFile: dict, path: str, rootFolderId):
    """
    Record an imported episode file on its episode row, the way the download import does.
    recordEpisodeFiles syncs the series from its metadata provider when the row is missing, so
    a special named S00Exx lands on its special. A file the provider does not list either gets
    a row of its own, titled from the file name. The series row takes only its status and root
    folder, and anime also its has_file flag.
    """
    episodeTable = media_types.episodeRow(mediaType)
    table, parentColumn = episodeTable
    season = _fileSeason(mediaType, scannedFile)
    episode = scannedFile.get("episode")
    size = scannedFile.get("file_size")
    quality = scannedFile.get("quality")
    unmatched = await media_status.recordEpisodeFiles(
        conn, episodeTable, seriesId, [(season, episode, path, size, quality)]
    )
    if unmatched:
        await conn.execute(
            f"""
            INSERT INTO {table} ({parentColumn}, season_number, episode_number, title, monitored,
                                 has_file, file_path, file_size, quality_detected)
            VALUES ($1, $2, $3, $4, TRUE, TRUE, $5, $6, $7)
            """,
            seriesId,
            season,
            episode,
            scannedFile.get("episode_title") or None,
            path,
            size,
            quality,
        )
    seriesTable = media_types.BY_KEY[mediaType].table
    seriesHasFile = ", has_file = TRUE" if mediaType == "anime" else ""
    await conn.execute(
        f"UPDATE {seriesTable} SET status = 'completed'{seriesHasFile}, "
        "root_folder_id = COALESCE(root_folder_id, $1), updated_at = NOW() WHERE id = $2",
        rootFolderId,
        seriesId,
    )


def _fileSeason(mediaType: str, scannedFile: dict) -> int:
    """
    The season a scanned file belongs to. A show file keeps season 0, its specials, and a file
    with no season is placed in season 1. Anime keeps no specials season, so 0 also means 1.
    """
    season = scannedFile.get("season")
    if mediaType == "show" and season is not None:
        return season
    return season or 1


async def _resolve_root_folder_id(conn, root_folder_path: str) -> Optional[int]:
    """Resolve the root_folders.id for a destination root path."""
    return await conn.fetchval("SELECT id FROM root_folders WHERE root_path = $1", root_folder_path)


async def _resolve_show_dest(conn, show_row, scanned_file, media_profile_id, source_path, root_folder_path):
    """Build the destination path for an imported show episode via the naming engine."""
    prof = None
    if media_profile_id:
        prof = await conn.fetchrow(
            "SELECT show_naming_format, show_folder_format, illegal_char_replacement, "
            "colon_replacement FROM media_profiles WHERE id = $1",
            media_profile_id,
        )
    naming = naming_tokens.namingFormat(prof, "show_naming_format")
    folder = naming_tokens.namingFormat(prof, "show_folder_format")
    illegal = naming_tokens.namingFormat(prof, "illegal_char_replacement")
    colon = naming_tokens.namingFormat(prof, "colon_replacement")
    season_number = _fileSeason("show", scanned_file)
    episode_info = {
        "season_number": season_number,
        "episode_number": scanned_file.get("episode"),
        # A multi-episode file is named with its whole range.
        "episode_numbers": scanned_file.get("episodes"),
        # The episode row's title names the file. The title read from the old name stands in when the row has none.
        "episode_title": await naming_tokens.episodeTitle(
            conn, show_row["id"], season_number, scanned_file.get("episode")
        )
        or scanned_file.get("episode_title")
        or "",
        "air_date": await naming_tokens.episodeAirDate(
            conn, show_row["id"], season_number, scanned_file.get("episode")
        ),
    }
    ctx = await naming_tokens.buildContext(
        naming_tokens.build_show_context, show_row, episode_info, source_path, Path(source_path).name
    )
    folder_name = naming_tokens.render(folder, ctx, illegal_replacement=illegal, colon_replacement=colon)
    filename = naming_tokens.render(
        naming, ctx, illegal_replacement=illegal, colon_replacement=colon, extension=Path(source_path).suffix
    )
    return os.path.join(root_folder_path, folder_name, filename)


async def _import_show(
    conn: asyncpg.Connection,
    matched_file: dict,
    root_folder_path: str,
    copy_mode: str,
    monitored: bool,
    media_profile_id: Optional[int],
    file_manager: FileManager,
    fetched: Optional[dict] = None,
    batchNames: Optional[List[str]] = None,
) -> dict:
    """
    Import a single show episode file. Find-or-create the show by TMDB id, organize
    the episode with the naming engine, and point the show at the organized file.
    This mirrors how the download organizer handles a completed show download.
    batchNames are the file names imported in the same request, which tell an episode split
    over two numbers from a stray number at the end of a title.
    """
    scanned_file = matched_file.get("scanned_file", {})
    source_path = scanned_file.get("file_path")
    if not source_path:
        raise ValueError("Scanned file has no path")
    if scanned_file.get("episode") is None:
        raise ValueError("The file name holds no episode number")

    tmdb_id = matched_file.get("tmdb_id") or matched_file.get("id")
    root_folder_id = await _resolve_root_folder_id(conn, root_folder_path)

    existing = await conn.fetchrow("SELECT id FROM shows WHERE tmdb_id = $1", tmdb_id) if tmdb_id else None
    if existing:
        show_id = existing["id"]
    else:
        # The matcher hands back the TMDB payload as it came, so it goes through the same
        # parser as a show added from search.
        parsed = tmdb_service.parse_tv_data(matched_file)
        created = await ShowRepository(conn).create(
            {
                **parsed,
                "title": parsed.get("title") or matched_file.get("title"),
                "tmdb_id": tmdb_id,
                "status": "completed",
                "monitored": monitored,
                "media_profile_id": media_profile_id,
                "root_folder_id": root_folder_id,
            }
        )
        show_id = created["id"]
        await show_sync.syncShowQuietly(conn, show_id, (fetched or {}).get(tmdb_id))

    show_row = dict(
        await conn.fetchrow(
            "SELECT id, title, first_air_date, release_date, tmdb_id, tvdb_id FROM shows WHERE id = $1", show_id
        )
    )
    # The numbers in the name decide, and the title breaks a tie where they and TMDB disagree,
    # such as a special released as S01E01 or one episode split over two numbers. A part keeps
    # its part number in the library file name, and a multi-episode file covers each episode.
    placement = await episode_matching.placeFile(
        conn,
        show_id,
        Path(source_path).name,
        batchNames,
        season=_fileSeason("show", scanned_file),
        episode=scanned_file.get("episode"),
    )
    scanned_file = {
        **scanned_file,
        "season": placement.season,
        "episode": placement.episodes[0],
        "episodes": placement.episodes,
    }
    destination_path = episode_matching.withPart(
        await _resolve_show_dest(conn, show_row, scanned_file, media_profile_id, source_path, root_folder_path),
        placement.part,
    )

    await run_in_threadpool(_placeFile, file_manager, source_path, destination_path, copy_mode)

    for episodeNumber in placement.episodes:
        await _recordEpisodeFile(
            conn, "show", show_id, {**scanned_file, "episode": episodeNumber}, destination_path, root_folder_id
        )
    if placement.how:
        await episode_matching.noteMatch(conn, show_id, placement)

    return {"id": show_id, "title": show_row["title"], "file_path": destination_path}


async def _resolve_anime_dest(conn, anime_row, scanned_file, media_profile_id, source_path, root_folder_path):
    """Build the destination path for an imported anime episode via the naming engine."""
    prof = None
    if media_profile_id:
        prof = await conn.fetchrow(
            "SELECT anime_naming_format, anime_folder_format, illegal_char_replacement, "
            "colon_replacement FROM media_profiles WHERE id = $1",
            media_profile_id,
        )
    naming = naming_tokens.namingFormat(prof, "anime_naming_format")
    folder = naming_tokens.namingFormat(prof, "anime_folder_format")
    illegal = naming_tokens.namingFormat(prof, "illegal_char_replacement")
    colon = naming_tokens.namingFormat(prof, "colon_replacement")
    episode_info = {
        "season_number": scanned_file.get("season") or 1,
        "episode_number": scanned_file.get("episode"),
        "absolute_episode": scanned_file.get("episode"),
        "episode_title": scanned_file.get("episode_title") or "",
    }
    ctx = await naming_tokens.buildContext(
        naming_tokens.build_anime_context, anime_row, episode_info, source_path, Path(source_path).name
    )
    folder_name = naming_tokens.render(folder, ctx, illegal_replacement=illegal, colon_replacement=colon)
    filename = naming_tokens.render(
        naming, ctx, illegal_replacement=illegal, colon_replacement=colon, extension=Path(source_path).suffix
    )
    return os.path.join(root_folder_path, folder_name, filename)


async def _import_anime(
    conn: asyncpg.Connection,
    matched_file: dict,
    root_folder_path: str,
    copy_mode: str,
    monitored: bool,
    media_profile_id: Optional[int],
    file_manager: FileManager,
    fetched: Optional[dict] = None,
) -> dict:
    """
    Import a single anime file. Find-or-create the anime by Anilist id, organize the
    episode with the naming engine, and point the anime at the organized file.
    """
    scanned_file = matched_file.get("scanned_file", {})
    source_path = scanned_file.get("file_path")
    if not source_path:
        raise ValueError("Scanned file has no path")
    if scanned_file.get("episode") is None:
        raise ValueError("The file name holds no episode number")

    anilist_id = matched_file.get("anilist_id") or matched_file.get("id")
    root_folder_id = await _resolve_root_folder_id(conn, root_folder_path)

    existing = await conn.fetchrow("SELECT id FROM anime WHERE anilist_id = $1", anilist_id) if anilist_id else None
    if existing:
        anime_id = existing["id"]
    else:
        row = await conn.fetchrow(
            """
            INSERT INTO anime (
                title, original_title, overview, poster_path, backdrop_path, release_date,
                genres, rating, popularity, anilist_id, mal_id, monitored, media_profile_id,
                root_folder_id, episodes, duration, season_year, season_period, format,
                source, studios, is_adult, has_file, status
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, $19, $20, $21, $22, $23, $24)
            RETURNING id
            """,
            matched_file.get("title"),
            matched_file.get("original_title"),
            matched_file.get("overview"),
            matched_file.get("poster_path"),
            matched_file.get("backdrop_path"),
            matched_file.get("release_date"),
            matched_file.get("genres"),
            matched_file.get("rating"),
            matched_file.get("popularity"),
            anilist_id,
            matched_file.get("mal_id"),
            monitored,
            media_profile_id,
            root_folder_id,
            matched_file.get("episodes"),
            matched_file.get("duration"),
            matched_file.get("season_year"),
            matched_file.get("season_period"),
            matched_file.get("format"),
            matched_file.get("source"),
            matched_file.get("studios"),
            matched_file.get("is_adult", False),
            True,
            "completed",
        )
        anime_id = row["id"]
        await anime_sync.syncAnimeQuietly(conn, anime_id, (fetched or {}).get(anilist_id))

    anime_row = {
        "title": matched_file.get("title"),
        "season_year": matched_file.get("season_year"),
        "tmdb_id": matched_file.get("tmdb_id"),
        "anilist_id": anilist_id,
        "mal_id": matched_file.get("mal_id"),
    }
    destination_path = await _resolve_anime_dest(
        conn, anime_row, scanned_file, media_profile_id, source_path, root_folder_path
    )

    await run_in_threadpool(_placeFile, file_manager, source_path, destination_path, copy_mode)

    await _recordEpisodeFile(conn, "anime", anime_id, scanned_file, destination_path, root_folder_id)

    return {"id": anime_id, "title": matched_file.get("title"), "file_path": destination_path}


class ScannedTrack(BaseModel):
    """One audio file found by a music scan, with the details read from its tags and names."""

    file_path: str
    file_name: Optional[str] = None
    file_size: Optional[int] = None
    artist: Optional[str] = None
    album_artist: Optional[str] = None
    album: Optional[str] = None
    disc: Optional[int] = None
    track: Optional[int] = None
    title: Optional[str] = None
    year: Optional[int] = None


class MusicScanRequest(BaseModel):
    """Request to scan a directory for audio files."""

    directory_path: str = Field(..., description="Path to directory to scan")
    recursive: bool = Field(True, description="Scan subdirectories recursively")


class MusicMatchRequest(BaseModel):
    """Request to match a scanned album's files to a chosen Deezer album."""

    deezer_album_id: int
    files: List[ScannedTrack]


class MusicImportAlbum(BaseModel):
    """One album to import, by its Deezer id and the files scanned for it."""

    deezer_album_id: int
    files: List[ScannedTrack]


class MusicImportRequest(BaseModel):
    """Request to import scanned albums into the music library."""

    directory_path: str = Field(..., description="The scanned directory every file must be inside")
    albums: List[MusicImportAlbum]
    root_folder_path: str = Field(..., description="Music root folder the files are organized into")
    copy_mode: str = Field("move", description="File operation: move or copy")
    media_profile_id: Optional[int] = Field(None, description="Media profile ID for naming conventions")
    monitored: bool = Field(False, description="Monitor imported albums, so missing tracks are searched")
    artist_monitored: bool = Field(False, description="Monitor new artists, so their new releases are added")


class ImportJobStarted(BaseModel):
    """A scan or import queued as a background job."""

    job_id: int


def _isDirectory(path: str) -> bool:
    return os.path.isdir(path)


async def _requireDirectory(path: str) -> None:
    """Refuse a path that is not an existing directory."""
    if not await run_in_threadpool(_isDirectory, path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Directory not found: {path}")


async def _requireMusicRootFolder(conn: asyncpg.Connection, rootFolderPath: str) -> asyncpg.Record:
    """The music root folder at the given path. Any other path is refused."""
    if not await run_in_threadpool(os.path.exists, rootFolderPath):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Root folder not found: {rootFolderPath}")
    rows = await conn.fetch("SELECT id, root_path FROM root_folders WHERE media_type = 'music'")

    def findRoot():
        resolved = library_paths.resolvePath(rootFolderPath)
        return next(
            (row for row in rows if row["root_path"] and library_paths.resolvePath(row["root_path"]) == resolved),
            None,
        )

    rootFolder = await run_in_threadpool(findRoot)
    if not rootFolder:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="The destination must be one of the music root folders"
        )
    return rootFolder


def _sourceProblem(paths: List[str], directory: str, downloadFolders: List[str], moving: bool) -> Optional[str]:
    """
    Why the import's files cannot be used, or None. Every file must sit inside the scanned
    directory, and a move may not take files from a download folder, where they may still be seeding.
    """
    scanned = [library_paths.resolvePath(directory)]
    for path in paths:
        if not library_paths.isInsideRoots(path, scanned):
            return f"{path} is outside the scanned directory {directory}"
        if moving and library_paths.isInsideRoots(path, downloadFolders):
            return f"{path} is in a download folder, where it may still be seeding. Import it with copy instead"
    return None


def _queueJob(task, jobId: int) -> str:
    """Send a job's task to the workers and return its Celery task id."""
    return task.delay(jobId).id


@router.post("/music/scan", response_model=ImportJobStarted, status_code=status.HTTP_202_ACCEPTED)
async def scanMusicDirectory(
    scan_request: MusicScanRequest,
    current_user: User = Depends(require_permission("system.admin")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Start a background scan of a directory for audio files the library does not track yet.
    The job groups the files into albums and matches each album to Deezer.
    """
    from app.tasks.library_import import run_music_scan

    await _requireDirectory(scan_request.directory_path)
    jobId = await library_import_jobs.createJob(
        conn,
        library_import_jobs.KIND_SCAN,
        scan_request.directory_path,
        {"recursive": scan_request.recursive},
        current_user.id,
    )
    await library_import_jobs.setTaskId(conn, jobId, _queueJob(run_music_scan, jobId))
    return ImportJobStarted(job_id=jobId)


@router.post("/music/match")
async def matchMusicAlbum(
    match_request: MusicMatchRequest,
    current_user: User = Depends(require_permission("system.admin")),
    db: asyncpg.Pool = Depends(get_statement_db),
):
    """Match a scanned album's files to the Deezer album the admin chose."""
    files = [scanned.model_dump() for scanned in match_request.files]
    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The album has no files")
    album = music_import.albumFromFiles(files)
    try:
        matched = await music_import.matchToDeezerAlbum(album, match_request.deezer_album_id)
        return (await music_import.markLibraryAlbums(db, [matched]))[0]
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"The Deezer lookup failed because of {e}"
        )


@router.get("/music/search")
async def searchMusicAlbums(
    query: str,
    current_user: User = Depends(require_permission("system.admin")),
):
    """Deezer albums for a typed search, for changing a scanned album's match."""
    if not query.strip():
        return []
    try:
        return await music_import.searchAlbums(query.strip())
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"The Deezer search failed because of {e}"
        )


@router.post("/music/import", response_model=ImportJobStarted, status_code=status.HTTP_202_ACCEPTED)
async def importMusic(
    import_request: MusicImportRequest,
    current_user: User = Depends(require_permission("system.admin")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Start a background import of scanned albums into the music library. Every file must sit
    inside the scanned directory. Each album runs in its own transaction, so an album that
    fails leaves the others imported. An import is refused while another one covers the same files.
    """
    from app.tasks.library_import import run_music_import

    if import_request.copy_mode not in ["move", "copy"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid copy_mode. Must be 'move' or 'copy'"
        )
    await _requireDirectory(import_request.directory_path)
    rootFolder = await _requireMusicRootFolder(conn, import_request.root_folder_path)
    paths = [scanned.file_path for album in import_request.albums for scanned in album.files]
    problem = await run_in_threadpool(
        _sourceProblem,
        paths,
        import_request.directory_path,
        await library_paths.downloadRoots(conn),
        import_request.copy_mode == "move",
    )
    if problem:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=problem)

    request = {
        "albums": [
            {"deezer_album_id": album.deezer_album_id, "files": [scanned.model_dump() for scanned in album.files]}
            for album in import_request.albums
        ],
        "root_folder_id": rootFolder["id"],
        "copy_mode": import_request.copy_mode,
        "media_profile_id": import_request.media_profile_id,
        "monitored": import_request.monitored,
        "artist_monitored": import_request.artist_monitored,
    }
    try:
        jobId = await library_import_jobs.createJob(
            conn, library_import_jobs.KIND_IMPORT, import_request.directory_path, request, current_user.id
        )
    except library_import_jobs.JobConflict as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))
    await library_import_jobs.setTaskId(conn, jobId, _queueJob(run_music_import, jobId))
    return ImportJobStarted(job_id=jobId)


@router.get("/jobs/{job_id}")
async def getImportJob(
    job_id: int,
    current_user: User = Depends(require_permission("system.admin")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """A library import job with its status, progress and result."""
    job = await library_import_jobs.getJob(conn, job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")
    return library_import_jobs.jobView(job)


@router.post("/jobs/{job_id}/cancel")
async def cancelImportJob(
    job_id: int,
    current_user: User = Depends(require_permission("system.admin")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Stop a library import job. A queued job ends at once. A running job stops at its next
    check, after the album or batch of files it is working on.
    """
    if not await library_import_jobs.getJob(conn, job_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import job not found")
    taskId = await library_import_jobs.requestCancel(conn, job_id)
    if taskId:
        from app.tasks.celery_app import celery_app

        try:
            celery_app.control.revoke(taskId)
        except Exception as e:
            # The job row is already cancelled, so a task that still starts returns at once.
            print(f"Could not revoke the task of import job {job_id} because of {e}")
    return library_import_jobs.jobView(await library_import_jobs.getJob(conn, job_id))
