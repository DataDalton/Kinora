"""
One notification for each storage problem that keeps downloads from starting or finishing.

A disk below the minimum free space, a root folder Kinora cannot use and a release that did not
fit are each announced once while they last, and again only when they come back. Nothing is
deleted here.
"""

import asyncio
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from app.services import notifications
from app.services.automation_settings import BYTES_PER_GB, loadAutomation
from app.services.seeding_rules import hasFreeSpace, minFreeLabel

logger = logging.getLogger(__name__)

# Free space below which a disk is announced as full while disk-space pausing is off.
FULL_DISK_BYTES = BYTES_PER_GB


def _sizeLabel(size: int) -> str:
    """A size in the unit that reads best, such as 700 MB or 12.5 GB."""
    gigabytes = size / BYTES_PER_GB
    return f"{gigabytes:.1f} GB" if gigabytes >= 1 else f"{size / 1024**2:.0f} MB"


def _freeBytes(path: str) -> Optional[int]:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def diskIsLow(path: str, automation: Dict[str, Any]) -> bool:
    """Whether the disk holding path is below the minimum free space, or nearly full when no minimum is set."""
    if automation["disk_pause_enabled"]:
        return not hasFreeSpace(path, automation)
    free = _freeBytes(path)
    return free is not None and free < FULL_DISK_BYTES


def folderCanTake(path: Optional[str], automation: Dict[str, Any], downloadPaths: Iterable[str] = ()) -> bool:
    """
    Whether a download folder works and has room, so a torrent error there is not its cause. A
    missing folder inside one of downloadPaths, the root folders' own, means its drive is gone. Any
    other folder this container cannot see says nothing and counts as working.
    """
    if not path:
        return True
    if not os.path.isdir(path):
        wanted = Path(path)
        return not any(wanted.is_relative_to(configured) for configured in downloadPaths if configured)
    return os.access(path, os.W_OK) and not diskIsLow(path, automation)


async def noteNoRoom(conn, folder: Optional[Dict[str, Any]], size: Optional[int], releaseTitle: Optional[str]) -> None:
    """Announce that a release did not fit in a folder's download path. Never raises."""
    if conn is None or not folder:
        return
    try:
        automation = await loadAutomation(conn)
        name = folder.get("name") or folder.get("root_path")
        needed = (
            f"{_sizeLabel(size)} on top of the {minFreeLabel(automation)} kept free" if size else "more free space"
        )
        await notifications.raiseCondition(
            conn,
            f"{notifications.DISK_ROOM_PREFIX}{folder['id']}",
            f"Not enough room in {name}",
            f"{releaseTitle or 'A release'} was skipped because it needs {needed}. "
            "Downloads that fit still start, and this one is tried again once there is room.",
            data={"root_folder_id": folder["id"]},
            detail=size or 0,
        )
    except Exception as e:
        logger.warning("Could not announce that %s has no room. %s", folder.get("name"), e)


async def _endOthers(conn, prefix: str, lasting: Iterable[str]) -> None:
    """End every raised problem of one kind that is not among the ones still lasting."""
    await conn.execute(
        "DELETE FROM raised_conditions WHERE starts_with(key, $1) AND key <> ALL($2::text[])", prefix, list(lasting)
    )


async def _checkDisks(conn, folders: List[Dict[str, Any]], automation: Dict[str, Any]) -> None:
    lowDisks: Dict[str, Dict[str, Any]] = {}
    for folder in folders:
        for path in (folder.get("root_path"), folder.get("download_path")):
            try:
                device = (await asyncio.to_thread(os.stat, path)).st_dev if path else None
            except OSError:
                device = None
            if device is None or not await asyncio.to_thread(diskIsLow, path, automation):
                continue
            entry = lowDisks.setdefault(f"{notifications.DISK_LOW_PREFIX}{device}", {"path": path, "names": []})
            if folder.get("name") not in entry["names"]:
                entry["names"].append(folder.get("name"))
    for key, entry in lowDisks.items():
        free = await asyncio.to_thread(_freeBytes, entry["path"])
        limit = minFreeLabel(automation) if automation["disk_pause_enabled"] else _sizeLabel(FULL_DISK_BYTES)
        paused = " Downloads to it are paused until there is room again." if automation["disk_pause_enabled"] else ""
        await notifications.raiseCondition(
            conn,
            key,
            "A disk is almost full",
            f"The disk for {', '.join(name for name in entry['names'] if name)} has {_sizeLabel(free or 0)} left, "
            f"below the minimum of {limit}.{paused}",
            severity=notifications.SEVERITY_ERROR,
        )
    await _endOthers(conn, notifications.DISK_LOW_PREFIX, lowDisks)


async def checkFolders(conn, folders: List[Dict[str, Any]]) -> None:
    """
    Announce the storage problems of the active root folders and end the ones that are over.
    folders are the rows checkAllFolders returns, with their health_status and health_message.
    """
    automation = await loadAutomation(conn)
    broken = []
    for folder in folders:
        if folder.get("health_status") != "error":
            continue
        key = f"{notifications.FOLDER_PROBLEM_PREFIX}{folder['id']}"
        broken.append(key)
        await notifications.raiseCondition(
            conn,
            key,
            f"{folder.get('name') or folder.get('root_path')} cannot be used",
            f"{folder.get('health_message') or 'The folder check failed'}. "
            "Downloads and imports for this folder fail until it works again.",
            severity=notifications.SEVERITY_ERROR,
            data={"root_folder_id": folder["id"]},
        )
    await _endOthers(conn, notifications.FOLDER_PROBLEM_PREFIX, broken)
    await _checkDisks(conn, folders, automation)

    byKey = {f"{notifications.DISK_ROOM_PREFIX}{folder['id']}": folder for folder in folders}
    noRoom = await conn.fetch(
        "SELECT key, detail FROM raised_conditions WHERE starts_with(key, $1)", notifications.DISK_ROOM_PREFIX
    )
    stillFull = [
        row["key"]
        for row in noRoom
        if row["key"] in byKey
        and not await asyncio.to_thread(
            hasFreeSpace, byKey[row["key"]].get("download_path"), automation, row["detail"] or 0
        )
    ]
    await _endOthers(conn, notifications.DISK_ROOM_PREFIX, stillFull)
