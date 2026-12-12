from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from typing import Optional
import asyncpg
import os
import shutil

from app.db import get_db
from app.schemas.files import (
    MediaFiles,
    FileInfo,
    QualityCutoff,
    RenameFileRequest,
    ManualImportRequest,
    DeleteFilesRequest,
    FileOperationResult,
)
from app.api.v1.endpoints.auth import get_current_user, require_media_permission
from app.schemas.user import User
from app.services import media_extras, media_files
from app.services import media_types
from app.services import music_quality
from app.services import rename_plan
from app.services import jellyfin
from app.services import release_vocab
from app.services import episode_files, library_paths
from app.schemas.bulk import RenameApplyRequest, RenameApplyResult, RenamePreviewResponse
from app.api.v1.endpoints.bulk import applyRenameEntries, previewResponse, validateFileType, validateMediaType
from app.services.playback.active_streams import removePath

router = APIRouter()


async def _requireTrackedFile(conn, media_type: str, media_id: int, row, path: str) -> str:
    """
    The resolved path when it is a file Kinora tracks for this item and sits inside a root
    folder. A tracked file is the item's own file, one of its stored versions, or one of
    its episode files. Any other path is refused with a 400.
    """
    resolved = await library_paths.requireLibraryPath(conn, path)
    candidates = [row.get("file_path")]
    candidates += (
        await conn.fetchval(
            "SELECT array_agg(file_path) FROM media_files WHERE media_type = $1 AND media_id = $2",
            media_type,
            media_id,
        )
        or []
    )
    episodeTable = media_types.episodeRow(media_type)
    if episodeTable:
        table, parentColumn = episodeTable
        candidates += (
            await conn.fetchval(
                f"SELECT array_agg(file_path) FROM {table} WHERE {parentColumn} = $1 AND file_path IS NOT NULL",
                media_id,
            )
            or []
        )
    if not any(candidate and library_paths.resolvePath(candidate) == resolved for candidate in candidates):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The file does not belong to this item",
        )
    return resolved


def _requirePlainName(newName: str) -> None:
    """Refuse a new name that holds a folder separator, so a rename keeps the file in its folder."""
    if newName in (".", "..") or "/" in newName or "\\" in newName:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The new name must be a file name without folders",
        )


async def _trackFileRows(conn, file_path: str) -> list[dict]:
    """
    File details for a track's own file. The stored row of its album is read when there is
    one. Otherwise the file is probed without storing a row, so the album keeps its rows.
    """
    stored = await conn.fetchrow("SELECT * FROM media_files WHERE file_path = $1", file_path)
    if stored:
        return [dict(stored)]
    attrs = await run_in_threadpool(media_files._probe, file_path, True)
    return [{**attrs, "file_path": file_path, "created_at": None}]


def _list_media_paths(file_path: str, media_type: str) -> list[str]:
    """
    List the physical media files for an item without probing them. Movies keep each
    downloaded version in the item folder, so all are listed. Albums and artists point at
    a folder of tracks. Shows and anime list their episode files instead.
    """
    from app.services.metadata_extractor import MetadataExtractor

    extractor = MetadataExtractor()
    is_audio = media_types.scopeOf(media_type) == "music"

    candidate_paths: list[str] = []
    base_dir = None
    if os.path.isdir(file_path):
        base_dir = file_path
    elif media_type == "movie":
        base_dir = os.path.dirname(file_path)
    else:
        candidate_paths = [file_path]

    if base_dir and os.path.isdir(base_dir):
        for name in sorted(os.listdir(base_dir)):
            item_path = os.path.join(base_dir, name)
            if os.path.isfile(item_path):
                candidate_paths.append(item_path)

    if is_audio:
        return [p for p in candidate_paths if extractor.is_audio_file(p)]
    # Extras with a Plex suffix and samples in a movie folder are no versions of the movie.
    return [
        p
        for p in candidate_paths
        if extractor.is_video_file(p) and (p == file_path or media_files.isVersionCandidate(os.path.basename(p)))
    ]


async def _compute_quality_cutoff(conn, media_type: str, media_id: int) -> Optional[QualityCutoff]:
    """
    Cutoff status for the detail-page badge. Music compares the album tier against the
    highest tier the profile allows, and video compares the file resolution against the
    highest resolution the profile allows. Returns None when no profile or no cutoff
    applies (so the badge is hidden rather than misleading).
    """
    mediaType = media_types.BY_KEY.get(media_type)
    if mediaType is None or mediaType.downloadAs != mediaType.key:
        return None

    table = mediaType.table
    # A series records quality per episode, so its most recently updated episode file stands for it.
    qualityColumn = "quality_detected"
    if mediaType.episodeTable:
        qualityColumn = (
            f"(SELECT quality_detected FROM {mediaType.episodeTable} WHERE {mediaType.episodeParentColumn} = $1 "
            "AND has_file ORDER BY updated_at DESC LIMIT 1) AS quality_detected"
        )
    item = await conn.fetchrow(
        f"SELECT media_profile_id, {qualityColumn}, upgrade_allowed FROM {table} WHERE id = $1",
        media_id,
    )
    if not item or not item["media_profile_id"]:
        return None

    profile = await conn.fetchrow(
        "SELECT upgrade_allowed, music_quality_tiers, movie_resolutions, "
        "show_resolutions, anime_resolutions FROM media_profiles WHERE id = $1",
        item["media_profile_id"],
    )
    if not profile:
        return None

    effective_upgrade = item["upgrade_allowed"] if item["upgrade_allowed"] is not None else profile["upgrade_allowed"]
    current = item["quality_detected"]

    if media_type == "album":
        cutoff = music_quality.top_tier(profile["music_quality_tiers"])
        if not cutoff:
            return None
        meets = music_quality.rank(current) >= music_quality.rank(cutoff) if current else False
        return QualityCutoff(
            meets_cutoff=meets,
            current_quality=music_quality.label(current) if current else None,
            cutoff_quality=music_quality.label(cutoff),
            upgrade_allowed=bool(effective_upgrade),
        )

    allowed = profile[media_types.profileColumn(media_type, "resolutions")] or []
    if not allowed:
        return None
    scores = release_vocab.RESOLUTION_SCORES
    top = max(allowed, key=lambda resolution: scores.get(resolution, 0))
    meets = scores.get(current, 0) >= scores.get(top, 0) if current else False
    return QualityCutoff(
        meets_cutoff=meets,
        current_quality=current,
        cutoff_quality=top,
        upgrade_allowed=bool(effective_upgrade),
    )


@router.get("/{media_type}/{media_id}", response_model=MediaFiles)
async def get_media_files(
    media_type: str,
    media_id: int,
    current_user: User = Depends(require_media_permission("view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Get files associated with a media item
    """
    table_name = validateFileType(media_type)

    title_column = media_types.BY_KEY[media_type].titleColumn
    # root_folder is display-only. Resolve its path from the item's root_folder_id. A track
    # has no root folder of its own and shows the one of its album.
    if media_type == media_types.TRACK.key:
        folderJoin = "LEFT JOIN albums parent ON m.album_id = parent.id LEFT JOIN root_folders rf ON parent.root_folder_id = rf.id"
    else:
        folderJoin = "LEFT JOIN root_folders rf ON m.root_folder_id = rf.id"
    # A series keeps its files on its episode rows, so its own row has no file path.
    filePathColumn = "NULL" if episode_files.isSeries(media_type) else "m.file_path"
    row = await conn.fetchrow(
        f"""
        SELECT m.id, m.{title_column} as title, {filePathColumn} as file_path,
               rf.root_path as root_folder_path
        FROM {table_name} m
        {folderJoin}
        WHERE m.id = $1
        """,
        media_id,
    )

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{media_type.capitalize()} not found",
        )

    files = []
    total_size = 0

    file_path = row.get("file_path")
    root_folder = row.get("root_folder_path")

    if episode_files.isSeries(media_type):
        episodes = await episode_files.episodeFiles(conn, media_type, media_id)
        paths = [e["file_path"] for e in episodes if os.path.isfile(e["file_path"])]
        stored = await media_files.sync_and_get(conn, media_type, media_id, paths, False) if paths else []
    elif file_path and os.path.exists(file_path):
        is_audio = media_types.scopeOf(media_type) == "music"
        if media_type == media_types.TRACK.key:
            stored = await _trackFileRows(conn, file_path) if os.path.isfile(file_path) else []
        else:
            # Listing the folder touches disk, so run it off the event loop.
            paths = await run_in_threadpool(_list_media_paths, file_path, media_type)
            # Read persisted metadata, probing (once) only files without a stored row.
            stored = await media_files.sync_and_get(conn, media_type, media_id, paths, is_audio)
    else:
        stored = []

    if stored:
        files = [
            FileInfo(
                file_path=r["file_path"],
                file_name=r.get("file_name") or os.path.basename(r["file_path"]),
                file_size=r.get("file_size"),
                quality=r.get("quality"),
                resolution=r.get("resolution"),
                codec=r.get("codec"),
                audio_codec=r.get("audio_codec"),
                audio_channels=r.get("audio_channels"),
                container=r.get("container"),
                bit_depth=r.get("bit_depth"),
                hdr=r.get("hdr") or False,
                created_at=r["created_at"].isoformat() if r.get("created_at") else None,
            )
            for r in stored
        ]
        total_size = sum(f.file_size or 0 for f in files)

    # Mode of the most recent completed download for this item (drives the Manual badge).
    download_mode = await conn.fetchval(
        """
        SELECT download_mode FROM download_history
        WHERE media_type = $1 AND media_id = $2 AND status = 'completed'
        ORDER BY completed_at DESC NULLS LAST LIMIT 1
        """,
        media_type,
        media_id,
    )

    quality_cutoff = await _compute_quality_cutoff(conn, media_type, media_id)

    return MediaFiles(
        media_type=media_type,
        media_id=media_id,
        media_title=row["title"],
        root_folder=root_folder,
        files=files,
        total_size=total_size,
        download_mode=download_mode,
        quality_cutoff=quality_cutoff,
    )


@router.post("/{media_type}/{media_id}/rename/preview", response_model=RenamePreviewResponse)
async def rename_file_preview(
    media_type: str,
    media_id: int,
    request: RenameFileRequest,
    current_user: User = Depends(require_media_permission("manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Show where a manual rename puts the file, using the same target as the rename itself. Changes nothing.
    """
    table_name = validateMediaType(media_type)

    row = await conn.fetchrow(
        f"SELECT * FROM {table_name} WHERE id = $1",
        media_id,
    )

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{media_type.capitalize()} not found",
        )

    _requirePlainName(request.new_name)
    filePath = await _requireTrackedFile(conn, media_type, media_id, row, request.file_path)
    entry = rename_plan.RenameEntry(
        mediaType=media_type,
        itemId=media_id,
        itemTitle=rename_plan.itemTitle(media_type, dict(row)),
        oldPath=filePath,
        newPath=rename_plan.planManualRename(filePath, request.new_name),
    )
    if not os.path.exists(filePath):
        entry.status = rename_plan.STATUS_ERROR
        entry.message = "File not found on disk"
    else:
        rename_plan.classifyEntries([entry])
    return previewResponse([entry])


@router.post("/{media_type}/{media_id}/rename", response_model=FileOperationResult)
async def rename_file(
    media_type: str,
    media_id: int,
    request: RenameFileRequest,
    current_user: User = Depends(require_media_permission("manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Rename a file associated with a media item
    """
    table_name = validateMediaType(media_type)

    row = await conn.fetchrow(
        f"SELECT * FROM {table_name} WHERE id = $1",
        media_id,
    )

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{media_type.capitalize()} not found",
        )

    _requirePlainName(request.new_name)
    filePath = await _requireTrackedFile(conn, media_type, media_id, row, request.file_path)
    if not os.path.exists(filePath):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found",
        )

    new_path = rename_plan.planManualRename(filePath, request.new_name)

    if request.expectedNewPath is not None and rename_plan.pathKey(request.expectedNewPath) != rename_plan.pathKey(
        new_path
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The target differs from the previewed path. Preview the rename again.",
        )

    if os.path.exists(new_path) and not rename_plan.isSameFile(filePath, new_path):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A file with that name already exists",
        )

    try:
        os.rename(filePath, new_path)
        jellyfin.queueLibraryUpdate([filePath], jellyfin.UPDATE_DELETED)
        jellyfin.queueLibraryUpdate([new_path], jellyfin.UPDATE_CREATED)

        async with conn.transaction():
            # A series records each file on its episode row. Other types record it on the item row.
            if episode_files.isSeries(media_type):
                await episode_files.moveEpisodeFile(conn, media_type, media_id, filePath, new_path)
            elif row.get("file_path") and library_paths.resolvePath(row["file_path"]) == filePath:
                await conn.execute(
                    f"UPDATE {table_name} SET file_path = $1, updated_at = NOW() WHERE id = $2",
                    new_path,
                    media_id,
                )
            await _moveStoredFileRow(conn, [filePath, request.file_path], new_path)

        return FileOperationResult(
            success=True,
            message="File renamed successfully",
            old_path=filePath,
            new_path=new_path,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to rename file: {str(e)}",
        )


async def _moveStoredFileRow(conn, oldPaths: list[str], newPath: str) -> None:
    """
    Point the stored media_files row of a renamed file at its new path and name. oldPaths
    holds the spellings the old path may be stored under. One row is kept and any other row
    for the old or new path is removed, since they all describe the renamed file.
    """
    keptId = await conn.fetchval("SELECT id FROM media_files WHERE file_path = ANY($1) ORDER BY id LIMIT 1", oldPaths)
    if keptId is None:
        return
    await conn.execute("DELETE FROM media_files WHERE file_path = ANY($1) AND id <> $2", oldPaths + [newPath], keptId)
    await conn.execute(
        "UPDATE media_files SET file_path = $1, file_name = $2, updated_at = NOW() WHERE id = $3",
        newPath,
        os.path.basename(newPath),
        keptId,
    )


async def _fetch_item_with_file(conn, media_type: str, media_id: int):
    """Load an item row, raising 404 when it is missing and 400 when it has no file on disk."""
    table_name = validateMediaType(media_type)

    row = await conn.fetchrow(
        f"SELECT * FROM {table_name} WHERE id = $1",
        media_id,
    )

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{media_type.capitalize()} not found",
        )

    # A series row records no path. Its episode rows do.
    if episode_files.isSeries(media_type):
        file_path = await episode_files.seriesFilePath(conn, media_type, media_id)
    else:
        file_path = row.get("file_path")
    if not file_path or not os.path.exists(file_path):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No file associated with this media item",
        )
    return row


@router.post("/{media_type}/{media_id}/auto-rename/preview", response_model=RenamePreviewResponse)
async def auto_rename_preview(
    media_type: str,
    media_id: int,
    current_user: User = Depends(require_media_permission("manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Show where the media profile naming format puts each file of one item. Changes nothing.
    """
    row = await _fetch_item_with_file(conn, media_type, media_id)
    plans = await rename_plan.buildPreview(conn, {media_type: [row]})
    return previewResponse([entry for plan in plans for entry in plan.entries])


@router.post("/{media_type}/{media_id}/auto-rename", response_model=RenameApplyResult)
async def auto_rename_files(
    media_type: str,
    media_id: int,
    request: RenameApplyRequest,
    current_user: User = Depends(require_media_permission("manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Rename one item's files using the media profile naming format, applying only the
    previewed entries whose paths still match.
    """
    await _fetch_item_with_file(conn, media_type, media_id)
    if any(entry.mediaType != media_type or entry.itemId != media_id for entry in request.entries):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Every entry must belong to this item",
        )
    return await applyRenameEntries(conn, request.entries)


@router.post("/{media_type}/{media_id}/manual-import", response_model=FileOperationResult)
async def manual_import(
    media_type: str,
    media_id: int,
    request: ManualImportRequest,
    current_user: User = Depends(require_media_permission("manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Manually assign a file inside a root folder to a media item. For a show or anime with an
    episode_id the file is assigned to that episode, which must belong to the item.
    """
    table_name = validateMediaType(media_type)

    row = await conn.fetchrow(
        f"SELECT id FROM {table_name} WHERE id = $1",
        media_id,
    )

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{media_type.capitalize()} not found",
        )

    filePath = await library_paths.requireLibraryPath(conn, request.file_path)
    if not os.path.exists(filePath):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found",
        )

    file_size = os.path.getsize(filePath) if os.path.isfile(filePath) else None
    # A series keeps its files per episode, so an import into one names the episode.
    episodeTable = media_types.episodeRow(media_type)
    if episodeTable and request.episode_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Choose the episode the file belongs to",
        )
    if request.episode_id is not None and episodeTable is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"A {media_types.labelOf(media_type)} has no episodes",
        )

    try:
        async with conn.transaction():
            if episodeTable:
                episodes, parentColumn = episodeTable
                updated = await conn.fetchval(
                    f"""
                    UPDATE {episodes}
                    SET file_path = $1, has_file = true, file_size = $2, updated_at = NOW()
                    WHERE id = $3 AND {parentColumn} = $4
                    RETURNING id
                    """,
                    filePath,
                    file_size,
                    request.episode_id,
                    media_id,
                )
                if updated is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Episode not found for this item",
                    )
                # Anime also records on the series row whether any episode has a file.
                if media_type == media_types.ANIME.key:
                    await conn.execute(
                        f"UPDATE {table_name} SET has_file = true, updated_at = NOW() WHERE id = $1",
                        media_id,
                    )
            else:
                await conn.execute(
                    f"""
                    UPDATE {table_name}
                    SET file_path = $1, has_file = true, file_size = $2, updated_at = NOW()
                    WHERE id = $3
                    """,
                    filePath,
                    file_size,
                    media_id,
                )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to import file: {str(e)}",
        )

    return FileOperationResult(
        success=True,
        message="File imported successfully",
        new_path=filePath,
    )


@router.post("/{media_type}/{media_id}/rescan", response_model=FileOperationResult)
async def rescan_files(
    media_type: str,
    media_id: int,
    current_user: User = Depends(require_media_permission("manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Rescan file system for changes to media item files. A show or anime checks the file
    recorded on each of its episodes.
    """
    table_name = validateFileType(media_type)

    row = await conn.fetchrow(
        f"SELECT * FROM {table_name} WHERE id = $1",
        media_id,
    )

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{media_type.capitalize()} not found",
        )

    if media_type in media_extras.OWNERS:
        await media_extras.indexQuietly(conn, media_type, media_id)

    if episode_files.isSeries(media_type):
        found, missing = await episode_files.rescanEpisodes(conn, media_type, media_id)
        return FileOperationResult(
            success=True,
            message=f"Rescan complete. {found} episode files found, {missing} missing.",
        )

    file_path = row.get("file_path")
    file_exists = file_path and os.path.exists(file_path)
    file_size = os.path.getsize(file_path) if file_exists and os.path.isfile(file_path) else None

    await conn.execute(
        f"""
        UPDATE {table_name}
        SET has_file = $1, file_size = $2, updated_at = NOW()
        WHERE id = $3
        """,
        file_exists,
        file_size,
        media_id,
    )

    return FileOperationResult(
        success=True,
        message=f"Rescan complete. File {'found' if file_exists else 'not found'}.",
        old_path=file_path,
    )


async def _deleteSeries(conn, media_type: str, media_id: int, table_name: str, deleteFiles: bool):
    """
    Remove a show or anime from the library. With deleteFiles its episode files are deleted
    first, and the delete is refused when any of them sits outside every root folder.
    """
    deleted: list[str] = []
    if deleteFiles:
        roots = await library_paths.configuredRoots(conn)
        episodes = await episode_files.episodeFiles(conn, media_type, media_id)
        if episode_files.outsideRoots(episodes, roots):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An episode file is outside every root folder, so no files were deleted",
            )
        deleted, errors = await episode_files.deleteEpisodeFiles(conn, media_type, media_id, roots)
        if errors:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to delete files: {'; '.join(errors[:3])}",
            )
        if deleted:
            jellyfin.queueLibraryUpdate(deleted, jellyfin.UPDATE_DELETED)

    await conn.execute(f"DELETE FROM {table_name} WHERE id = $1", media_id)
    await media_files.delete_for_item(conn, media_type, media_id)

    message = "Removed from library"
    if deleteFiles:
        message += f" and {len(deleted)} episode files deleted from disk" if deleted else " (no files found to delete)"
    return FileOperationResult(success=True, message=message)


@router.delete("/{media_type}/{media_id}", response_model=FileOperationResult)
async def delete_media(
    media_type: str,
    media_id: int,
    request: DeleteFilesRequest,
    current_user: User = Depends(require_media_permission("manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Delete a media item from library, optionally deleting files from disk. Files are only
    deleted when the item's path sits inside a configured root folder. A show or anime
    deletes the file recorded on each of its episodes.
    """
    table_name = validateFileType(media_type)

    row = await conn.fetchrow(
        f"SELECT * FROM {table_name} WHERE id = $1",
        media_id,
    )

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{media_type.capitalize()} not found",
        )

    if episode_files.isSeries(media_type):
        return await _deleteSeries(conn, media_type, media_id, table_name, request.delete_files)

    file_path = row.get("file_path")
    files_deleted = False

    if request.delete_files and file_path and os.path.exists(file_path):
        file_path = await library_paths.requireLibraryPath(conn, file_path)
        try:
            if os.path.isfile(file_path) or os.path.isdir(file_path):
                await removePath(file_path)
                files_deleted = True
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to delete files: {str(e)}",
            )

    if files_deleted:
        jellyfin.queueLibraryUpdate([file_path], jellyfin.UPDATE_DELETED)

    await conn.execute(f"DELETE FROM {table_name} WHERE id = $1", media_id)
    await media_files.delete_for_item(conn, media_type, media_id)

    message = "Removed from library"
    if request.delete_files:
        message += " and files deleted from disk" if files_deleted else " (no files found to delete)"

    return FileOperationResult(
        success=True,
        message=message,
        old_path=file_path if files_deleted else None,
    )


async def _removeVersionFile(conn, file_path: str) -> None:
    """Delete one version file from disk when it sits inside a root folder, and tell Jellyfin it is gone."""
    await library_paths.requireLibraryPath(conn, file_path)
    if not os.path.isfile(file_path):
        return
    try:
        await removePath(file_path)
    except OSError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete file: {str(e)}",
        )
    jellyfin.queueLibraryUpdate([file_path], jellyfin.UPDATE_DELETED)


async def _deleteEpisodeVersion(conn, media_type: str, media_id: int, file_path: str) -> FileOperationResult:
    """
    Delete one episode file of a show or anime and clear the file recorded on that episode
    row. Only a file recorded on one of the series' episodes may be removed.
    """
    episode = await episode_files.findEpisodeByPath(conn, media_type, media_id, file_path)
    if episode is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found for this item",
        )
    await _removeVersionFile(conn, file_path)
    async with conn.transaction():
        await media_files.delete_one(conn, episode["file_path"])
        await episode_files.clearEpisodeFile(conn, media_type, media_id, episode["id"])
    return FileOperationResult(
        success=True,
        message="Episode file deleted",
        old_path=file_path,
    )


@router.delete("/{media_type}/{media_id}/version", response_model=FileOperationResult)
async def delete_version(
    media_type: str,
    media_id: int,
    file_path: str,
    current_user: User = Depends(require_media_permission("manage")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Delete a single version file of an item from disk, keeping the item and its other
    versions. Only a file tracked for this item may be removed. When the deleted file
    was the item's primary file, the item is repointed at the largest remaining version.
    """
    table_name = validateFileType(media_type)

    if episode_files.isSeries(media_type):
        return await _deleteEpisodeVersion(conn, media_type, media_id, file_path)

    if media_type == media_types.TRACK.key:
        # A track has one file, its own, and no stored versions.
        tracked = await conn.fetchval(
            "SELECT id FROM tracks WHERE id = $1 AND file_path = $2",
            media_id,
            file_path,
        )
    else:
        tracked = await conn.fetchrow(
            "SELECT id FROM media_files WHERE media_type = $1 AND media_id = $2 AND file_path = $3",
            media_type,
            media_id,
            file_path,
        )
    if not tracked:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="File not found for this item",
        )

    await _removeVersionFile(conn, file_path)
    await media_files.delete_one(conn, file_path)

    # Repoint the item's primary file when the deleted version was the primary. Pick the
    # largest remaining version, or clear the file when none remain.
    item = await conn.fetchrow(f"SELECT file_path FROM {table_name} WHERE id = $1", media_id)
    if item and item["file_path"] == file_path:
        remaining = await conn.fetchrow(
            "SELECT file_path, file_size FROM media_files "
            "WHERE media_type = $1 AND media_id = $2 "
            "ORDER BY file_size DESC NULLS LAST LIMIT 1",
            media_type,
            media_id,
        )
        if remaining:
            await conn.execute(
                f"UPDATE {table_name} SET file_path = $1, file_size = $2, updated_at = NOW() WHERE id = $3",
                remaining["file_path"],
                remaining["file_size"],
                media_id,
            )
        else:
            await conn.execute(
                f"UPDATE {table_name} SET file_path = NULL, has_file = FALSE, updated_at = NOW() WHERE id = $1",
                media_id,
            )

    return FileOperationResult(
        success=True,
        message="Version deleted",
        old_path=file_path,
    )
