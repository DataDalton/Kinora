from fastapi import APIRouter, Depends, HTTPException, status, Query
from typing import List, Optional
from datetime import datetime
import asyncpg

from app.db import get_db
from app.db.listing import MAX_OFFSET
from app.services import media_status
from app.services import media_types
from app.schemas.history import DownloadHistory, DownloadHistoryCreate, DownloadHistoryUpdate, DownloadHistoryStats
from app.api.v1.endpoints.auth import (
    check_media_permission,
    get_current_user,
    require_media_permission,
    require_permission,
)
from app.core.permissions import mediaPermission
from app.schemas.user import User

router = APIRouter()

# Permission to read history rows of a pasted link or torrent, which belong to no library.
UNMAPPED_HISTORY_PERMISSION = "system.downloads"


def historyRowPermission(mediaType: Optional[str]) -> str:
    """The permission a user needs to read a download history row of this media type."""
    if mediaType == media_types.UNMAPPED_KEY:
        return UNMAPPED_HISTORY_PERMISSION
    return mediaPermission(mediaType, "view")


def viewableHistoryTypes(user) -> list[str]:
    """The recorded media types whose download history rows the user may read."""
    held = set(getattr(user, "permissions", None) or [])
    recordedTypes = (*media_types.DOWNLOAD_KEYS, media_types.UNMAPPED_KEY)
    return [mediaType for mediaType in recordedTypes if historyRowPermission(mediaType) in held]


def visibleHistoryConditions(user, mediaType: Optional[str] = None) -> tuple[list[str], list]:
    """
    WHERE conditions and their parameters that keep download history rows to the media types
    the user may view, and to mediaType when one is given. A mediaType the user may not view is
    refused with a 403. Parameters are numbered from $1.
    """
    conditions: list[str] = []
    params: list = []
    if "system.admin" not in (user.permissions or []):
        params.append(viewableHistoryTypes(user))
        conditions.append(f"media_type = ANY(${len(params)}::text[])")
    if mediaType:
        if mediaType != media_types.UNMAPPED_KEY:
            check_media_permission(user, mediaType, "view")
        params.append(mediaType)
        conditions.append(f"media_type = ${len(params)}")
    return conditions, params


@router.get("/", response_model=List[DownloadHistory])
async def get_download_history(
    skip: int = Query(0, ge=0, le=MAX_OFFSET),
    limit: int = Query(50, ge=1, le=500),
    media_type: Optional[str] = None,
    media_id: Optional[int] = None,
    status: Optional[str] = None,
    indexer: Optional[str] = None,
    was_upgrade: Optional[bool] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Get download history with optional filters. Only rows of media types the user may view are
    listed, and a media_type filter the user may not view is refused with a 403.
    """
    conditions, params = visibleHistoryConditions(current_user, media_type)
    query = "SELECT * FROM download_history WHERE " + " AND ".join(["TRUE", *conditions])
    param_count = len(params) + 1

    if media_id is not None:
        query += f" AND media_id = ${param_count}"
        params.append(media_id)
        param_count += 1

    if status:
        query += f" AND status = ${param_count}"
        params.append(status)
        param_count += 1

    if indexer:
        query += f" AND indexer = ${param_count}"
        params.append(indexer)
        param_count += 1

    if was_upgrade is not None:
        query += f" AND was_upgrade = ${param_count}"
        params.append(was_upgrade)
        param_count += 1

    if date_from:
        query += f" AND started_at >= ${param_count}"
        params.append(date_from)
        param_count += 1

    if date_to:
        query += f" AND started_at <= ${param_count}"
        params.append(date_to)
        param_count += 1

    query += f" ORDER BY started_at DESC LIMIT ${param_count} OFFSET ${param_count + 1}"
    params.extend([limit, skip])

    rows = await conn.fetch(query, *params)
    return [DownloadHistory(**dict(row)) for row in rows]


@router.get("/stats", response_model=DownloadHistoryStats)
async def get_download_stats(
    media_type: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Download history counts over the media types the user may view, or over media_type alone.
    A media_type the user may not view is refused with a 403.
    """
    conditions, params = visibleHistoryConditions(current_user, media_type)
    where_clause = f" WHERE {' AND '.join(conditions)}" if conditions else ""

    stats = await conn.fetchrow(
        f"""
        SELECT
            COUNT(*) as total_downloads,
            COUNT(*) FILTER (WHERE status IN {media_status.sqlList(media_status.COMPLETED_STATUSES)}) as completed,
            COUNT(*) FILTER (WHERE status IN {media_status.sqlList(media_status.FAILED_STATUSES)}) as failed,
            COUNT(*) FILTER (WHERE status IN {media_status.ACTIVE_DOWNLOAD_SQL}) as in_progress,
            COALESCE(SUM(size), 0) as total_size_bytes,
            COUNT(*) FILTER (WHERE was_upgrade = true) as upgrades
        FROM download_history{where_clause}
        """,
        *params,
    )

    return DownloadHistoryStats(
        total_downloads=stats["total_downloads"],
        completed=stats["completed"],
        failed=stats["failed"],
        in_progress=stats["in_progress"],
        total_size_bytes=stats["total_size_bytes"],
        upgrades=stats["upgrades"],
    )


@router.get("/statuses")
async def get_status_groups(current_user: User = Depends(get_current_user)):
    """The download statuses that count as active, completed and failed."""
    return {
        "active": list(media_status.ACTIVE_DOWNLOAD_STATUSES),
        "completed": list(media_status.COMPLETED_STATUSES),
        "failed": list(media_status.FAILED_STATUSES),
    }


# Types whose detail pages show download history. A track and an artist show the history of
# the albums their downloads are recorded against.
HISTORY_TYPES = (*media_types.DOWNLOAD_KEYS, media_types.TRACK.key, media_types.ARTIST.key)


async def historyTargets(conn: asyncpg.Connection, mediaType: str, mediaId: int):
    """
    The media type and item ids the download history of one library item is recorded under.
    A track downloads as its album and an artist as each of its albums.
    """
    if mediaType == media_types.TRACK.key:
        albumId = await conn.fetchval("SELECT album_id FROM tracks WHERE id = $1", mediaId)
        return media_types.ALBUM.key, [albumId] if albumId is not None else []
    if mediaType == media_types.ARTIST.key:
        rows = await conn.fetch("SELECT id FROM albums WHERE artist_id = $1", mediaId)
        return media_types.ALBUM.key, [row["id"] for row in rows]
    return mediaType, [mediaId]


def requireHistoryType(mediaType: str) -> None:
    """Refuse a media type without download history with a 400."""
    if mediaType not in HISTORY_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid media type. Must be one of: {', '.join(HISTORY_TYPES)}",
        )


@router.get("/media/{media_type}/{media_id}", response_model=List[DownloadHistory])
async def get_media_history(
    media_type: str,
    media_id: int,
    current_user: User = Depends(require_media_permission("view")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Get download history for a specific media item. A track lists its album's downloads and
    an artist lists the downloads of all of its albums.
    """
    requireHistoryType(media_type)
    recordedType, recordedIds = await historyTargets(conn, media_type, media_id)

    rows = await conn.fetch(
        """
        SELECT * FROM download_history
        WHERE media_type = $1 AND media_id = ANY($2::int[])
        ORDER BY started_at DESC
        """,
        recordedType,
        recordedIds,
    )
    return [DownloadHistory(**dict(row)) for row in rows]


# Declared before /{history_id} so the fixed path is matched first.
@router.get("/indexers", response_model=List[str])
async def get_used_indexers(
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    The indexers used by download history rows of the media types the user may view.
    """
    conditions, params = visibleHistoryConditions(current_user)
    where_clause = f" WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = await conn.fetch(
        f"SELECT DISTINCT indexer FROM download_history{where_clause} ORDER BY indexer ASC", *params
    )
    return [row["indexer"] for row in rows]


@router.get("/{history_id}", response_model=DownloadHistory)
async def get_history_entry(
    history_id: int,
    current_user: User = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Get a specific download history entry. Needs view permission for the entry's media type.
    """
    row = await conn.fetchrow("SELECT * FROM download_history WHERE id = $1", history_id)

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="History entry not found",
        )

    required = historyRowPermission(row["media_type"])
    if required not in (current_user.permissions or []):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Permission '{required}' required",
        )

    return DownloadHistory(**dict(row))


@router.post("/{history_id}/retry-import", response_model=DownloadHistory)
async def retry_import(
    history_id: int,
    current_user: User = Depends(require_permission("system.downloads")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Run the import again for a download whose import failed, for example after files were
    added to the torrent or the profile's never-import list was changed.
    """
    row = await conn.fetchrow(
        f"UPDATE download_history SET status = '{media_status.IMPORTING_STATUS}', error_message = NULL, "
        "updated_at = NOW() WHERE id = $1 AND status = 'import_failed' RETURNING *",
        history_id,
    )
    if not row:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only downloads whose import failed can be retried",
        )

    from app.tasks.download_monitor import process_completed_download

    process_completed_download.delay(row["torrent_hash"])
    return DownloadHistory(**dict(row))


@router.post("/", response_model=DownloadHistory, status_code=status.HTTP_201_CREATED)
async def create_history_entry(
    history_data: DownloadHistoryCreate,
    current_user: User = Depends(require_permission("system.downloads")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Create a new download history entry
    """
    row = await conn.fetchrow(
        """
        INSERT INTO download_history (
            media_type, media_id, episode_id, torrent_hash, torrent_title,
            indexer, indexer_page_url, torrent_url, magnet_link, info_hash,
            quality, source, size, seeders, download_client, save_path,
            status, progress, was_upgrade
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, 'pending', 0.0, false)
        RETURNING *
        """,
        history_data.media_type,
        history_data.media_id,
        history_data.episode_id,
        history_data.torrent_hash,
        history_data.torrent_title,
        history_data.indexer,
        history_data.indexer_page_url,
        history_data.torrent_url,
        history_data.magnet_link,
        history_data.info_hash,
        history_data.quality,
        history_data.source,
        history_data.size,
        history_data.seeders,
        history_data.download_client,
        history_data.save_path,
    )

    return DownloadHistory(**dict(row))


@router.put("/{history_id}", response_model=DownloadHistory)
async def update_history_entry(
    history_id: int,
    update_data: DownloadHistoryUpdate,
    current_user: User = Depends(require_permission("system.downloads")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Update a download history entry
    """
    existing = await conn.fetchrow("SELECT * FROM download_history WHERE id = $1", history_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="History entry not found",
        )

    update_fields = []
    values = []
    param_count = 1

    if update_data.status is not None:
        # A status change ends any import retry window, and a later failed import starts a new one.
        update_fields.append(f"status = ${param_count}")
        update_fields.append("import_retry_started_at = NULL")
        values.append(update_data.status)
        param_count += 1

    if update_data.progress is not None:
        update_fields.append(f"progress = ${param_count}")
        values.append(update_data.progress)
        param_count += 1

    if update_data.error_message is not None:
        update_fields.append(f"error_message = ${param_count}")
        values.append(update_data.error_message)
        param_count += 1

    if update_data.completed_at is not None:
        update_fields.append(f"completed_at = ${param_count}")
        values.append(update_data.completed_at)
        param_count += 1

    if update_data.was_upgrade is not None:
        update_fields.append(f"was_upgrade = ${param_count}")
        values.append(update_data.was_upgrade)
        param_count += 1

    if not update_fields:
        return DownloadHistory(**dict(existing))

    update_fields.append("updated_at = NOW()")
    values.append(history_id)

    query = f"""
        UPDATE download_history SET {", ".join(update_fields)}
        WHERE id = ${param_count}
        RETURNING *
    """

    row = await conn.fetchrow(query, *values)
    return DownloadHistory(**dict(row))


@router.delete("/{history_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_history_entry(
    history_id: int,
    current_user: User = Depends(require_permission("system.downloads")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Delete a download history entry
    """
    existing = await conn.fetchrow("SELECT id FROM download_history WHERE id = $1", history_id)
    if not existing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="History entry not found",
        )

    await conn.execute("DELETE FROM download_history WHERE id = $1", history_id)
    return None


@router.delete("/media/{media_type}/{media_id}", status_code=status.HTTP_204_NO_CONTENT)
async def clear_media_history(
    media_type: str,
    media_id: int,
    current_user: User = Depends(require_permission("system.downloads")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Clear all download history for a specific media item, with the same scope the media
    history read uses
    """
    requireHistoryType(media_type)
    recordedType, recordedIds = await historyTargets(conn, media_type, media_id)

    await conn.execute(
        "DELETE FROM download_history WHERE media_type = $1 AND media_id = ANY($2::int[])",
        recordedType,
        recordedIds,
    )
    return None


@router.delete("/", status_code=status.HTTP_204_NO_CONTENT)
async def clear_all_history(
    media_type: Optional[str] = None,
    older_than_days: Optional[int] = None,
    current_user: User = Depends(require_permission("system.downloads")),
    conn: asyncpg.Connection = Depends(get_db),
):
    """
    Clear download history with optional filters
    """
    query = "DELETE FROM download_history WHERE 1=1"
    params = []
    param_count = 1

    if media_type:
        query += f" AND media_type = ${param_count}"
        params.append(media_type)
        param_count += 1

    if older_than_days:
        query += f" AND started_at < NOW() - make_interval(days => ${param_count})"
        params.append(older_than_days)
        param_count += 1

    await conn.execute(query, *params)
    return None
