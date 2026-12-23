"""
Manual import queue.

Holds video files from completed downloads that could not be auto-organized
(usually because season/episode numbers could not be parsed), and resolves them
once a user maps them to a media item and (for shows/anime) a season/episode.
"""

import asyncio
import os
import logging
from pathlib import Path
from typing import Optional, Dict, Any

from app.services.file_manager import FileManager
from app.services import media_files, media_status, media_types, naming_tokens
from app.services.metadata_extractor import MetadataExtractor
from app.services.folder_selector import folderSelector

logger = logging.getLogger(__name__)


async def queue_unmatched_file(
    conn,
    torrent_hash: str,
    torrent_name: str,
    file_path: str,
    media_type: str,
    media_id: int,
    root_folder_id: Optional[int],
    reason: Optional[str] = None,
) -> None:
    """Insert a file into the import queue if not already present, with why it was not imported."""
    try:
        size = os.path.getsize(file_path) if os.path.exists(file_path) else None
    except OSError:
        size = None

    await conn.execute(
        """
        INSERT INTO import_queue (
            torrent_hash, torrent_name, file_path, size, media_type, media_id,
            root_folder_id, error_message, status
        )
        SELECT $1::varchar, $2::text, $3::text, $4::bigint, $5::varchar, $6::integer, $7::integer, $8::text, 'pending'
        WHERE NOT EXISTS (
            SELECT 1 FROM import_queue WHERE torrent_hash = $1 AND file_path = $3
        )
        """,
        torrent_hash,
        torrent_name,
        file_path,
        size,
        media_type,
        media_id,
        root_folder_id,
        reason,
    )


async def _get_profile_settings(conn, media_id: int, media_type: str) -> Dict[str, Any]:
    table = media_types.itemTable(media_type)
    if not table:
        return {}
    row = await conn.fetchrow(
        f"""
        SELECT mp.use_hardlinks, mp.illegal_char_replacement, mp.colon_replacement,
               mp.movie_naming_format, mp.movie_folder_format,
               mp.show_naming_format, mp.show_folder_format,
               mp.anime_naming_format, mp.anime_folder_format
        FROM {table} m
        LEFT JOIN media_profiles mp ON m.media_profile_id = mp.id
        WHERE m.id = $1
        """,
        media_id,
    )
    return dict(row) if row else {}


async def resolve_import_item(
    conn,
    item: Dict[str, Any],
    media_id: int,
    season_number: Optional[int],
    episode_number: Optional[int],
) -> str:
    """
    Organize a queued file into the library using the resolved media mapping.
    Returns the final destination path. Raises on failure.
    """
    media_type = item["media_type"]
    source_path = item["file_path"]
    root_folder_id = item.get("root_folder_id")

    if not os.path.exists(source_path):
        raise FileNotFoundError(f"Source file no longer exists: {source_path}")

    root_folder = await folderSelector.getFolder(conn, root_folder_id) if root_folder_id else None
    if not root_folder:
        raise ValueError("No root folder available for this import")
    root_path = root_folder["root_path"]

    metadata_extractor = MetadataExtractor()
    profile = await _get_profile_settings(conn, media_id, media_type)
    file_manager = FileManager(use_hardlinks=profile.get("use_hardlinks") is not False)
    illegal_replacement = naming_tokens.namingFormat(profile, "illegal_char_replacement")
    colon_replacement = naming_tokens.namingFormat(profile, "colon_replacement")
    source_ext = Path(source_path).suffix
    # ffprobe runs in a thread so the API event loop keeps serving other requests.
    file_metadata = await asyncio.to_thread(metadata_extractor.extract_metadata, source_path)
    quality_detected = file_metadata.get("quality") if file_metadata else None

    if media_type == "movie":
        movie = await conn.fetchrow("SELECT title, release_date, tmdb_id FROM movies WHERE id = $1", media_id)
        if not movie:
            raise ValueError("Movie not found")
        naming = naming_tokens.namingFormat(profile, "movie_naming_format")
        folder = naming_tokens.namingFormat(profile, "movie_folder_format")
        nameContext = await naming_tokens.buildContext(
            naming_tokens.build_movie_context, dict(movie), source_path, Path(source_path).name
        )
        folder_name = naming_tokens.render(
            folder,
            nameContext,
            illegal_replacement=illegal_replacement,
            colon_replacement=colon_replacement,
        )
        filename = naming_tokens.render(
            naming,
            nameContext,
            illegal_replacement=illegal_replacement,
            colon_replacement=colon_replacement,
            extension=source_ext,
        )
        # An existing library file is kept and the new one lands beside it. Raises when the
        # file cannot be placed, so the item is never marked as having a file it lacks.
        destination = file_manager.link_into_library(source_path, os.path.join(root_path, folder_name, filename))
        await conn.execute(
            """
            UPDATE movies SET status = 'completed', has_file = TRUE,
                file_path = $1, file_size = $2, quality_detected = $3, root_folder_id = $4, updated_at = NOW()
            WHERE id = $5
            """,
            destination,
            os.path.getsize(destination),
            quality_detected,
            root_folder_id,
            media_id,
        )
        media_files.queueFileProbe(destination, media_type, media_id)
        return destination

    if media_type in ("show", "anime"):
        if episode_number is None:
            raise ValueError("Episode number is required for shows and anime")
        table = media_types.BY_KEY[media_type].table
        media = await conn.fetchrow(f"SELECT * FROM {table} WHERE id = $1", media_id)
        if not media:
            raise ValueError(f"{media_type} not found")
        # The episode row is checked before any file is placed, so a file never lands in
        # the library for an episode the library does not have.
        episodeTable = media_types.episodeRow(media_type)
        # Season 0 holds a show's specials. Anime keeps no specials season, so 0 also means 1.
        if media_type == "show" and season_number is not None:
            season = season_number
        else:
            season = season_number or 1
        await media_status.ensureEpisodeRows(conn, episodeTable, media_id, [(season, episode_number)])
        if await media_status.findEpisodeRowId(conn, episodeTable, media_id, season, episode_number) is None:
            raise ValueError(f"No season {season} episode {episode_number} in the library for this {media_type}")

        episodeInfo = {
            "season_number": season,
            "episode_number": episode_number,
            "episode_title": "",
        }
        if media_type == "show":
            episodeInfo["air_date"] = await naming_tokens.episodeAirDate(
                conn, media_id, episodeInfo["season_number"], episode_number
            )
            naming = naming_tokens.namingFormat(profile, "show_naming_format")
            folder = naming_tokens.namingFormat(profile, "show_folder_format")
            nameContext = await naming_tokens.buildContext(
                naming_tokens.build_show_context, dict(media), episodeInfo, source_path, Path(source_path).name
            )
        else:
            naming = naming_tokens.namingFormat(profile, "anime_naming_format")
            folder = naming_tokens.namingFormat(profile, "anime_folder_format")
            nameContext = await naming_tokens.buildContext(
                naming_tokens.build_anime_context, dict(media), episodeInfo, source_path, Path(source_path).name
            )

        folder_name = naming_tokens.render(
            folder,
            nameContext,
            illegal_replacement=illegal_replacement,
            colon_replacement=colon_replacement,
        )
        filename = naming_tokens.render(
            naming,
            nameContext,
            illegal_replacement=illegal_replacement,
            colon_replacement=colon_replacement,
            extension=source_ext,
        )
        destination = file_manager.link_into_library(source_path, os.path.join(root_path, folder_name, filename))
        # Files are tracked on the episode row. The series row only takes its status, and
        # anime also its has_file flag, matching the automatic import.
        seriesHasFile = ", has_file = TRUE" if media_type == "anime" else ""
        async with conn.transaction():
            await media_status.recordEpisodeFiles(
                conn,
                episodeTable,
                media_id,
                [(season, episode_number, destination, os.path.getsize(destination), quality_detected)],
            )
            await conn.execute(
                f"UPDATE {table} SET status = {media_status.SERIES_STATUS_AFTER_IMPORT.format(mediaType=media_type)}"
                f"{seriesHasFile}, root_folder_id = $1, updated_at = NOW() WHERE id = $2",
                root_folder_id,
                media_id,
                list(media_status.ACTIVE_DOWNLOAD_STATUSES),
            )
        media_files.queueFileProbe(destination, media_type, media_id)
        return destination

    raise ValueError(f"Unsupported media type for import: {media_type}")
