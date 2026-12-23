"""
Picks the root folder a download someone starts by hand goes to.

The chosen folder is where the import places the files, and its paired download folder is where
the download client saves them, so both stay on one filesystem and the import can hardlink.
"""

from typing import Any, Dict, Optional, Tuple

from fastapi import HTTPException, status

from app.services import media_types
from app.services.automation_settings import BYTES_PER_GB, loadAutomation
from app.services.folder_selector import folderSelector


async def recordTarget(db, mediaType: str, mediaId: Optional[int]) -> Tuple[str, Optional[int]]:
    """
    The media type and id a download is recorded under. A track is recorded as its album,
    the way the import and the album's download history expect, and other types as given.
    """
    recordAs = media_types.downloadType(mediaType)
    if recordAs is None or recordAs.key == mediaType or mediaId is None:
        return mediaType, mediaId
    if mediaType == media_types.TRACK.key:
        return recordAs.key, await db.fetchval("SELECT album_id FROM tracks WHERE id = $1", mediaId)
    return mediaType, mediaId


async def requireDownloadFolder(
    db, mediaType: str, itemFolderId: Optional[int], chosenFolderId: Optional[int] = None, size: Optional[int] = None
) -> Dict[str, Any]:
    """
    The root folder for a download, which is the chosen one, then the item's own, then the one
    the folder rules pick. Answers 400 when no folder is active, 503 when the folder cannot be
    used and 507 when a release of this size does not fit.
    """
    from app.services.seeding_rules import hasFreeSpace, minFreeLabel

    scope = media_types.scopeOf(mediaType) if media_types.itemTable(mediaType) else None
    folder = await folderSelector.selectFolder(
        db, mediaType=scope or mediaType, overrideFolderId=chosenFolderId or itemFolderId
    )
    if not folder:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"No active root folder configured for {mediaType}"
        )
    if folder.get("health_status") == "error":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Root folder '{folder['name']}' is unhealthy: {folder.get('health_message', 'Unknown error')}",
        )
    automation = await loadAutomation(db)
    if size and not hasFreeSpace(folder["download_path"], automation, size):
        raise HTTPException(
            status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
            detail=(
                f"Not enough free space in '{folder['name']}' for this release "
                f"(needs {size // BYTES_PER_GB} GB, keeping {minFreeLabel(automation)} free)"
            ),
        )
    return folder
