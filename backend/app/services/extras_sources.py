"""
Extras left behind in the download folder of a title that is already in the library.

An importer such as Radarr or Sonarr hardlinks a release's main video into the library and often
skips its extras, which stay in the torrent's folder while it seeds. A library file with more
than one link has a twin with the same inode in a download folder, and that twin's folder is the
torrent's folder. Its extras, found with the rules of app.services.extras_detection, are
hardlinked into the title's folder, an extras folder keeping its name and every folder below it,
and a file with a Plex suffix going to the folder of its kind. An extra from a season folder of
the torrent goes to the library's folder of that season when there is one.

Files are only ever hardlinked. A download folder on another filesystem than the library cannot
be linked from, and its extras are skipped and reported, never copied. Nothing is deleted or
moved, and the torrent's own files are only read, so seeding goes on untouched. An extra whose
inode is already anywhere in the title's folder is skipped, so running again links nothing new.

A library import is the one exception. carryExtras brings the extras of the folder a title was
imported from along with its main files, moved or copied as the import chose.

Titles whose media profile turns off import_extra_files are left alone. linkOwners serves one
title after an import and a batch of titles for the backfill, with one walk of the download
folders for the whole batch.
"""

import asyncio
import errno
import logging
import os
import shutil
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set, Tuple

from app.services import extras_detection, file_types, library_paths, media_extras

logger = logging.getLogger(__name__)

Owner = Tuple[str, int]
Inode = Tuple[int, int]


@dataclass
class LinkResult:
    """What one title's pass did. Paths are the library paths linked and the download paths skipped."""

    sources: List[str] = field(default_factory=list)
    linked: List[str] = field(default_factory=list)
    present: int = 0
    crossDevice: List[str] = field(default_factory=list)
    failed: List[str] = field(default_factory=list)


@dataclass
class _Target:
    """A title's library folder, its main files and the library folder of each season."""

    folder: str
    mainFiles: List[str]
    series: bool
    seasonFolders: Dict[int, str]


def _inodeOf(path: str) -> Optional[Tuple[Inode, int]]:
    """The device and inode of a file and its link count, or None when it can't be read."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return (info.st_dev, info.st_ino), info.st_nlink


def findTwins(downloadRoots: Iterable[str], wanted: Set[Inode]) -> Dict[Inode, str]:
    """
    The download path of each wanted inode, from one walk of the download folders. A video's
    inode is read from its directory entry, and only a match is stat'ed to compare the device.
    """
    inodes = {inode for _device, inode in wanted}
    twins: Dict[Inode, str] = {}
    for root in downloadRoots:
        stack = [root]
        while stack and len(twins) < len(wanted):
            current = stack.pop()
            try:
                entries = list(os.scandir(current))
            except OSError:
                continue
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                        continue
                    if not entry.is_file(follow_symlinks=False) or entry.inode() not in inodes:
                        continue
                    if not file_types.isVideo(entry.name):
                        continue
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                key = (info.st_dev, info.st_ino)
                if key in wanted:
                    twins.setdefault(key, entry.path)
    return twins


def torrentFolderOf(twin: str, downloadRoots: Iterable[str]) -> Optional[str]:
    """
    The torrent's folder of a download file, the folder holding it or the one above its season
    folder. None for a file directly in a download folder, whose neighbours belong to other torrents.
    """
    folder = os.path.dirname(twin)
    if extras_detection.seasonOfFolder(os.path.basename(folder)) is not None:
        folder = os.path.dirname(folder)
    roots = {os.path.normpath(root) for root in downloadRoots}
    normalized = os.path.normpath(folder)
    if normalized in roots or not any(normalized.startswith(root + os.sep) for root in roots):
        return None
    return folder


def _inodesUnder(folder: str) -> Set[Inode]:
    """The device and inode of every file under a folder."""
    found: Set[Inode] = set()
    for current, _dirs, files in os.walk(folder):
        for name in files:
            inode = _inodeOf(os.path.join(current, name))
            if inode is not None:
                found.add(inode[0])
    return found


def _uniquePath(path: str) -> str:
    """A path that does not exist yet, a counter added before the extension when needed."""
    if not os.path.lexists(path):
        return path
    base, extension = os.path.splitext(path)
    counter = 2
    while os.path.lexists(f"{base}.{counter}{extension}"):
        counter += 1
    return f"{base}.{counter}{extension}"


def linkExtras(target: _Target, torrentFolder: str, twins: List[str], result: LinkResult) -> None:
    """Hardlink the extras of one torrent folder into a title's folder."""
    try:
        libraryDevice = os.stat(target.folder).st_dev
    except OSError as e:
        result.failed.append(f"{target.folder} ({e})")
        return
    present = _inodesUnder(target.folder)
    for path, *_rest in extras_detection.findExtras(torrentFolder, twins, True):
        placement = extras_detection.libraryPlacement(path, torrentFolder)
        source = _inodeOf(path)
        if placement is None or source is None:
            continue
        if source[0] in present:
            result.present += 1
            continue
        if source[0][0] != libraryDevice:
            result.crossDevice.append(path)
            continue
        season, relative = placement
        base = (
            target.seasonFolders.get(season, target.folder) if target.series and season is not None else target.folder
        )
        destination = _uniquePath(os.path.join(base, relative))
        try:
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            os.link(path, destination)
        except OSError as e:
            if e.errno == errno.EXDEV:
                result.crossDevice.append(path)
            else:
                result.failed.append(f"{path} ({e.strerror or e})")
            continue
        present.add(source[0])
        result.linked.append(destination)


def _carryExtras(target: _Target, sourceFolder: str, mainFiles: List[str], move: bool) -> List[str]:
    """Move or copy the extras of a source folder into a title's folder. Returns the library paths placed."""
    placed = []
    for path, *_rest in extras_detection.findExtras(sourceFolder, mainFiles, target.series):
        placement = extras_detection.libraryPlacement(path, sourceFolder)
        if placement is None:
            continue
        season, relative = placement
        base = (
            target.seasonFolders.get(season, target.folder) if target.series and season is not None else target.folder
        )
        destination = _uniquePath(os.path.join(base, relative))
        try:
            os.makedirs(os.path.dirname(destination), exist_ok=True)
            if move:
                shutil.move(path, destination)
            else:
                shutil.copy2(path, destination)
        except OSError as e:
            logger.warning("Could not bring the extra %s into %s. %s", path, target.folder, e)
            continue
        placed.append(destination)
    return placed


async def carryExtras(
    conn, ownerType: str, ownerId: int, sourceFolder: str, mainFiles: List[str], move: bool
) -> List[str]:
    """
    Bring the extras of the folder a title was imported from into its library folder, the way a
    library import brings its main files, moved or copied. An extras folder keeps its name and
    every folder below it. Returns the library paths placed, none for a profile that turns off
    import_extra_files.
    """
    target = await _target(conn, ownerType, ownerId)
    if target is None or pathKey(sourceFolder) == pathKey(target.folder):
        return []
    placed = await asyncio.to_thread(_carryExtras, target, sourceFolder, mainFiles, move)
    _announce(placed)
    return placed


def pathKey(path: str) -> str:
    """A path in the form two spellings of one folder share."""
    return os.path.normcase(os.path.normpath(path))


async def _target(conn, ownerType: str, ownerId: int) -> Optional[_Target]:
    """The library folder and main files of a title whose profile imports extras, or None."""
    table = media_extras.OWNERS[ownerType][0]
    allowed = await conn.fetchval(
        f"SELECT COALESCE(mp.import_extra_files, TRUE) FROM {table} t "
        "LEFT JOIN media_profiles mp ON mp.id = t.media_profile_id WHERE t.id = $1",
        ownerId,
    )
    if not allowed:
        return None
    folder, mainFiles = await media_extras.ownerFolder(conn, ownerType, ownerId)
    if not folder:
        return None
    seasonFolders: Dict[int, str] = {}
    if ownerType != "movie":
        episodeTable, parentColumn = media_extras._EPISODE_TABLES[ownerType]
        rows = await conn.fetch(
            f"SELECT season_number, file_path FROM {episodeTable} WHERE {parentColumn} = $1 "
            "AND file_path IS NOT NULL AND season_number IS NOT NULL",
            ownerId,
        )
        for row in rows:
            parent = os.path.dirname(row["file_path"])
            if extras_detection.seasonOfFolder(os.path.basename(parent)) == row["season_number"]:
                seasonFolders.setdefault(row["season_number"], parent)
    return _Target(folder, mainFiles, ownerType != "movie", seasonFolders)


def _linkAll(targets: Dict[Owner, _Target], downloadRoots: List[str]) -> Dict[Owner, LinkResult]:
    """The blocking part of linkOwners, one walk of the download folders and the links."""
    linkedFiles: Dict[Owner, List[Tuple[Inode, str]]] = {}
    for owner, target in targets.items():
        for path in target.mainFiles:
            if os.path.isdir(path):
                continue
            inode = _inodeOf(path)
            if inode is not None and inode[1] > 1:
                linkedFiles.setdefault(owner, []).append((inode[0], path))
    results = {owner: LinkResult() for owner in targets}
    if not linkedFiles:
        return results
    twins = findTwins(downloadRoots, {inode for files in linkedFiles.values() for inode, _path in files})
    for owner, files in linkedFiles.items():
        byFolder: Dict[str, List[str]] = {}
        for inode, _path in files:
            twin = twins.get(inode)
            folder = torrentFolderOf(twin, downloadRoots) if twin else None
            if folder is not None:
                byFolder.setdefault(folder, []).append(twin)
        for folder, folderTwins in byFolder.items():
            results[owner].sources.append(folder)
            linkExtras(targets[owner], folder, folderTwins, results[owner])
    return results


async def linkOwners(conn, owners: List[Owner]) -> Dict[Owner, LinkResult]:
    """
    Hardlink the extras left in the download folders of each title into its library folder, and
    record the search. Returns what each title's pass did.
    """
    downloadRoots = [root for root in await library_paths.downloadRoots(conn) if os.path.isdir(root)]
    targets: Dict[Owner, _Target] = {}
    for ownerType, ownerId in owners:
        target = await _target(conn, ownerType, ownerId)
        if target is not None:
            targets[(ownerType, ownerId)] = target
    results = await asyncio.to_thread(_linkAll, targets, downloadRoots) if targets and downloadRoots else {}
    for (ownerType, ownerId), result in results.items():
        for path in result.crossDevice:
            print(
                f"Not linking the extra {path} because its download folder is on another filesystem than the library"
            )
        for problem in result.failed:
            print(f"Could not link the extra {problem}")
        if result.linked:
            print(f"Linked {len(result.linked)} extra(s) of {ownerType} {ownerId} from {', '.join(result.sources)}")
            _announce(result.linked)
    await conn.executemany(
        "INSERT INTO media_extra_scans (owner_type, owner_id, scanned_at, sources_checked_at) "
        "VALUES ($1, $2, NOW(), NOW()) ON CONFLICT (owner_type, owner_id) DO UPDATE SET sources_checked_at = NOW()",
        owners,
    )
    return results


def _announce(paths: List[str]) -> None:
    """Tell Jellyfin about the linked files. A failure is logged."""
    try:
        from app.services.jellyfin import UPDATE_CREATED, queueLibraryUpdate

        queueLibraryUpdate(paths, UPDATE_CREATED)
    except Exception as e:
        logger.warning(f"Jellyfin was not told about the linked extras. {e}")


async def refreshOwner(conn, ownerType: str, ownerId: int) -> Dict[str, int]:
    """Link one title's extras from its download folder, then index its extras. Returns the index counts and links made."""
    results = await linkOwners(conn, [(ownerType, ownerId)])
    result = results.get((ownerType, ownerId), LinkResult())
    counts = await media_extras.indexOwner(conn, ownerType, ownerId)
    return {**counts, "linked": len(result.linked), "crossDevice": len(result.crossDevice)}


# Titles with a file whose download folder was never searched, for the backfill.
_UNCHECKED_SQL = """
    SELECT owner_type, owner_id FROM (
        SELECT 'movie' AS owner_type, m.id AS owner_id FROM movies m WHERE m.has_file AND m.file_path IS NOT NULL
        UNION ALL
        SELECT 'show', s.id FROM shows s WHERE EXISTS (SELECT 1 FROM episodes e WHERE e.show_id = s.id AND e.has_file)
        UNION ALL
        SELECT 'anime', a.id FROM anime a
        WHERE EXISTS (SELECT 1 FROM anime_episodes e WHERE e.anime_id = a.id AND e.has_file)
    ) items
    WHERE NOT EXISTS (
        SELECT 1 FROM media_extra_scans sc
        WHERE sc.owner_type = items.owner_type AND sc.owner_id = items.owner_id AND sc.sources_checked_at IS NOT NULL
    )
    ORDER BY owner_type, owner_id
    LIMIT $1
"""


async def uncheckedOwners(conn, limit: int) -> List[Owner]:
    rows = await conn.fetch(_UNCHECKED_SQL, limit)
    return [(row["owner_type"], row["owner_id"]) for row in rows]
