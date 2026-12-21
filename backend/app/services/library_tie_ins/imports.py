"""
What follows an import for the library tie-ins.

After the import of a movie, show or anime download, noteImport records which torrent each
imported video came from, fills skip markers members shared for those files, and sends a
notification that the item is ready to play when the item is monitored, since Watch mode
showed it as arriving.
"""

import logging
from typing import Any, Iterable, List, Optional, Sequence

from app.services.library_tie_ins import release_files

logger = logging.getLogger(__name__)

READY_PREFIX = "ready_to_play_"


def readyText(title: str, episodes: Sequence[Sequence[Any]]) -> str:
    """The notification title for an import, such as Show S01E06 is ready to play."""
    numbered = sorted({(season, episode) for season, episode in episodes if episode is not None})
    if not numbered:
        return f"{title} is ready to play"
    if len(numbered) == 1:
        season, episode = numbered[0]
        label = f"S{season:02d}E{episode:02d}" if season is not None else f"episode {episode}"
        return f"{title} {label} is ready to play"
    return f"{len(numbered)} episodes of {title} are ready to play"


async def _monitored(conn, mediaType: str, mediaId: int) -> bool:
    table = {"movie": "movies", "show": "shows", "anime": "anime"}.get(mediaType)
    if table is None:
        return False
    return bool(await conn.fetchval(f"SELECT monitored FROM {table} WHERE id = $1", mediaId))


async def noteImport(
    conn,
    infoHash: Optional[str],
    mediaType: str,
    mediaId: int,
    paths: Iterable[str],
    episodes: Sequence[Sequence[Any]] = (),
    title: Optional[str] = None,
) -> None:
    """Record the release of the imported videos, fill shared markers and notify. Never raises."""
    paths = [path for path in paths if path]
    if mediaType not in release_files.VIDEO_TYPES or not paths:
        return
    try:
        await release_files.noteImported(conn, infoHash, mediaType, mediaId, paths)
    except Exception as e:
        logger.warning(f"Could not record the release of the files of torrent {(infoHash or '')[:8]}. {e}")
    try:
        from app.services.mesh import markers

        fileIds: List[int] = [
            row["id"]
            for row in await conn.fetch("SELECT id FROM media_files WHERE file_path = ANY($1::text[])", paths)
        ]
        await markers.fillFiles(conn, fileIds)
    except Exception as e:
        logger.warning(f"Could not fill shared markers for torrent {(infoHash or '')[:8]}. {e}")
    try:
        if await _monitored(conn, mediaType, mediaId):
            from app.services.notifications import SEVERITY_SUCCESS, create_notification

            await create_notification(
                f"{READY_PREFIX}{mediaType}_{mediaId}",
                readyText(title or "A new download", episodes),
                None,
                SEVERITY_SUCCESS,
                {"media_type": mediaType, "media_id": mediaId},
                conn=conn,
            )
    except Exception as e:
        logger.warning(f"Could not send the ready to play notification for {mediaType} {mediaId}. {e}")
