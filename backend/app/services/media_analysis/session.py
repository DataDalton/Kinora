"""
The media analysis part of a play session response.

markers lists the confident markers of the session's file as {kind, start, end}. thumbnails
gives the sheet layout with one stream link per sheet, or None when the file has no sheets or
its sheets belong to an earlier version of the file, in which case the stale row is removed so
the next pass makes new ones.
"""

import asyncio
import logging
from typing import Any, Dict, Optional

from app.services.media_analysis import markers, store, thumbnails

logger = logging.getLogger(__name__)


async def thumbnailsFor(conn, row: Dict[str, Any], playSessionId: str, token: str) -> Optional[Dict[str, Any]]:
    stored = await store.thumbnailsFor(conn, row["id"])
    if stored is None or not stored.get("sheet_count"):
        return None
    current = await asyncio.to_thread(thumbnails.keyForPath, row["id"], row["file_path"])
    if current is None or store.keyOfPath(stored.get("path")) != current:
        await conn.execute("DELETE FROM media_thumbnails WHERE media_file_id = $1", row["id"])
        return None
    interval = stored["interval_seconds"]
    return {
        "interval": int(interval) if float(interval).is_integer() else interval,
        "columns": stored["columns"],
        "rows": stored["rows"],
        "tileWidth": stored["tile_width"],
        "tileHeight": stored["tile_height"],
        "sheets": [
            f"/stream/{playSessionId}/thumbs/{thumbnails.sheetName(index)}?t={token}"
            for index in range(stored["sheet_count"])
        ],
    }


async def sessionAnalysis(conn, row: Dict[str, Any], playSessionId: str, token: str) -> Dict[str, Any]:
    """markers and thumbnails of a play session response. A read failure leaves both empty."""
    try:
        return {
            "markers": markers.offered(await store.markersFor(conn, row["id"])),
            "thumbnails": await thumbnailsFor(conn, row, playSessionId, token),
        }
    except Exception as error:
        logger.warning(f"Could not read the analysis of file {row.get('id')}. {error}")
        return {"markers": [], "thumbnails": None}
