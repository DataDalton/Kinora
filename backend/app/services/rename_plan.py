"""
Rename planning shared by the rename preview and the rename apply.

Target paths come from planItemPaths, which takes an item row, its naming settings, its
base folder, and the media files found under it, and returns one entry per file. It
never writes to disk or the database. The only disk reads below it are the media info
probes behind the naming tokens. classifyEntries then marks each entry as a change, as
unchanged, or as a conflict.

The preview and the apply both reach planItemPaths through planRow, so the paths a
preview shows are the paths an apply recomputes. applyEntries moves only entries whose
recomputed paths match the previewed ones, and reports the rest as stale.
"""

import asyncio
import os
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from app.services import (
    episode_files,
    episode_matching,
    extras_detection,
    file_types,
    library_paths,
    media_types,
    naming_tokens,
)

STATUS_CHANGE = "change"
STATUS_UNCHANGED = "unchanged"
STATUS_CONFLICT = "conflict"
STATUS_ERROR = "error"
STATUS_APPLIED = "applied"
STATUS_STALE = "stale"

# Types with files of their own. Artists are accepted and produce no entries.
RENAMEABLE_TYPES = tuple(mediaType.key for mediaType in media_types.DOWNLOAD_TYPES)

PROFILE_NAMING_COLUMNS = (
    "movie_naming_format, movie_folder_format, show_naming_format, show_folder_format, "
    "anime_naming_format, anime_folder_format, music_artist_folder_format, music_album_folder_format, "
    "music_track_naming_format, music_multi_disc_format, illegal_char_replacement, colon_replacement"
)


@dataclass
class NamingConfig:
    """Naming formats for one media type, with the profile values or the built in defaults."""

    fileFormat: str = ""
    folderFormat: str = ""
    illegalReplacement: str = ""
    colonReplacement: str = " -"
    artistFolderFormat: str = ""
    albumFolderFormat: str = ""
    trackFormat: str = ""
    multiDiscFormat: str = ""


@dataclass
class RenameEntry:
    """One file of one item, with where it is now and where the naming format puts it."""

    mediaType: str
    itemId: int
    itemTitle: Optional[str]
    oldPath: Optional[str]
    newPath: Optional[str]
    status: str = ""
    message: Optional[str] = None
    # Order of the file within its item. The first planned file sets the item's file_path.
    position: int = 0


@dataclass
class RowPlan:
    """Entries for one item plus the row they were planned from."""

    mediaType: str
    row: dict
    entries: List[RenameEntry] = field(default_factory=list)


def namingFromProfile(mediaType: str, profile: Optional[dict]) -> NamingConfig:
    """Resolve the naming formats for a media type from a profile row, or defaults when absent."""
    config = NamingConfig(
        illegalReplacement=naming_tokens.namingFormat(profile, "illegal_char_replacement"),
        colonReplacement=naming_tokens.namingFormat(profile, "colon_replacement"),
    )
    if mediaType in ("movie", "show", "anime"):
        config.fileFormat = naming_tokens.namingFormat(profile, f"{mediaType}_naming_format")
        config.folderFormat = naming_tokens.namingFormat(profile, f"{mediaType}_folder_format")
    elif mediaType == "album":
        config.artistFolderFormat = naming_tokens.namingFormat(profile, "music_artist_folder_format")
        config.albumFolderFormat = naming_tokens.namingFormat(profile, "music_album_folder_format")
        config.trackFormat = naming_tokens.namingFormat(profile, "music_track_naming_format")
        config.multiDiscFormat = naming_tokens.namingFormat(profile, "music_multi_disc_format")
    return config


def itemTopFolder(filePath: str, rootPath: Optional[str]) -> str:
    """Return the item's top level folder (root/<ItemFolder>) or the file's directory."""
    if not rootPath:
        return filePath if os.path.isdir(filePath) else os.path.dirname(filePath)
    try:
        rel = os.path.relpath(filePath, rootPath)
    except ValueError:
        return os.path.dirname(filePath)
    first = rel.split(os.sep)[0]
    if first in ("", ".", ".."):
        return os.path.dirname(filePath)
    return os.path.join(rootPath, first)


def walkMedia(folder: str, extensions: set) -> List[str]:
    """List media files under a folder in sorted order, or the path itself when it is a file."""
    if os.path.isfile(folder):
        return [folder]
    found = []
    for dirpath, _dirs, files in os.walk(folder):
        for name in files:
            if Path(name).suffix.lower() in extensions:
                found.append(os.path.join(dirpath, name))
    return sorted(found)


def itemTitle(mediaType: str, row: dict) -> Optional[str]:
    return row.get("name") if mediaType == "artist" else row.get("title")


def _albumGenre(row: dict) -> Optional[str]:
    genres = row.get("genres") or []
    if not genres:
        return None
    first = genres[0]
    return first.get("name") if isinstance(first, dict) else first


def _parseEpisode(fileName: str) -> dict:
    # Imported here so the planner can load without the Celery task module.
    from app.tasks.download_monitor import parse_episode_info

    return parse_episode_info(fileName)


def _fileEpisodes(row: dict, src: str, season: int, first: int) -> List[int]:
    """
    Every episode a file covers, so a multi-episode file keeps its whole range when renamed.
    The episodes the file is recorded on decide, together with the range its name carries.
    """
    numbers = {first}
    for recordedSeason, number in (row.get("episode_file_numbers") or {}).get(src, ()):
        if (recordedSeason if recordedSeason is not None else 1) == season:
            numbers.add(number)
    ref = episode_matching.parseFile(src)
    if ref is not None and ref.episodes[0] == first:
        numbers.update(ref.episodes)
    return sorted(numbers)


def planItemPaths(
    mediaType: str,
    row: dict,
    naming: NamingConfig,
    basePath: str,
    sourceFiles: List[str],
    trackRows: Optional[List[dict]] = None,
    episodeParser: Callable[[str], dict] = _parseEpisode,
) -> List[RenameEntry]:
    """
    Render the target path of every source file of one item. Returns entries with an
    empty status, or with the error status for files that cannot be named. Writes
    nothing, so the preview and the apply share it.
    """
    itemId = row["id"]
    title = itemTitle(mediaType, row)
    illegal = naming.illegalReplacement
    colon = naming.colonReplacement
    entries: List[RenameEntry] = []

    def entry(src: str, newPath: Optional[str], position: int, message: Optional[str] = None) -> RenameEntry:
        return RenameEntry(
            mediaType=mediaType,
            itemId=itemId,
            itemTitle=title,
            oldPath=src,
            newPath=newPath,
            status=STATUS_ERROR if message else "",
            message=message,
            position=position,
        )

    if mediaType == "movie":
        for position, src in enumerate(sourceFiles):
            ctx = naming_tokens.build_movie_context(dict(row), src, os.path.basename(src))
            folderName = naming_tokens.render(
                naming.folderFormat, ctx, illegal_replacement=illegal, colon_replacement=colon
            )
            fileName = naming_tokens.render(
                naming.fileFormat,
                ctx,
                illegal_replacement=illegal,
                colon_replacement=colon,
                extension=Path(src).suffix,
            )
            entries.append(entry(src, os.path.join(basePath, folderName, fileName), position))
        return entries

    if mediaType in ("show", "anime"):
        for position, src in enumerate(sourceFiles):
            ep = episodeParser(os.path.basename(src))
            if ep.get("episode_number") is None:
                entries.append(entry(src, None, position, "No episode number found in the file name"))
                continue
            episodeInfo = {
                # Season 0 holds a show's specials. Anime keeps no specials season, so 0 also means 1.
                "season_number": (
                    ep["season_number"]
                    if mediaType == "show" and ep.get("season_number") is not None
                    else ep.get("season_number") or 1
                ),
                "episode_number": ep["episode_number"],
                "episode_title": ep.get("episode_title") or "",
                "absolute_episode": ep.get("absolute_episode"),
            }
            episodeInfo["episode_numbers"] = _fileEpisodes(
                row, src, episodeInfo["season_number"], episodeInfo["episode_number"]
            )
            if mediaType == "show":
                # The first episode a file covers gives its air date and its title.
                numbers = (episodeInfo["season_number"], (episodeInfo["episode_numbers"] or [ep["episode_number"]])[0])
                episodeInfo["air_date"] = (row.get("episode_air_dates") or {}).get(numbers, "")
                episodeInfo["episode_title"] = (row.get("episode_titles") or {}).get(numbers) or episodeInfo[
                    "episode_title"
                ]
                ctx = naming_tokens.build_show_context(dict(row), episodeInfo, src, os.path.basename(src))
            else:
                ctx = naming_tokens.build_anime_context(dict(row), episodeInfo, src, os.path.basename(src))
            folderName = naming_tokens.render(
                naming.folderFormat, ctx, illegal_replacement=illegal, colon_replacement=colon
            )
            # A part of an episode split over several files keeps its part suffix.
            fileName = episode_matching.withPart(
                naming_tokens.render(
                    naming.fileFormat,
                    ctx,
                    illegal_replacement=illegal,
                    colon_replacement=colon,
                    extension=Path(src).suffix,
                ),
                episode_matching.libraryPart(src),
            )
            entries.append(entry(src, os.path.join(basePath, folderName, fileName), position))
        return entries

    if mediaType == "album":
        tracks = trackRows or []
        useMeta = len(tracks) == len(sourceFiles)
        isMultiDisc = any((t.get("disk_number") or 1) > 1 for t in tracks)
        trackFormat = naming.multiDiscFormat if isMultiDisc else naming.trackFormat
        formats = (naming.artistFolderFormat, naming.albumFolderFormat, trackFormat)
        # Format, bitrate and quality come from the file, so it is probed only when a format uses one.
        probeFiles = naming_tokens.usesTokens(formats, naming_tokens.MUSIC_AUDIO_TOKENS)
        releaseDate = row.get("release_date")
        year = releaseDate.year if releaseDate and hasattr(releaseDate, "year") else None
        genre = _albumGenre(row)
        for position, src in enumerate(sourceFiles):
            idx = position + 1
            if useMeta:
                meta = tracks[position]
                discNumber = meta.get("disk_number") or 1
                trackNumber = meta.get("track_position") or idx
                trackTitle = meta.get("title") or Path(src).stem
            else:
                discNumber, trackNumber, trackTitle = 1, idx, Path(src).stem
            ctx = naming_tokens.build_music_context(
                artist=row.get("artist_name") or "Unknown Artist",
                album=row.get("title"),
                year=year,
                track=trackNumber,
                disc=discNumber,
                title=trackTitle,
                genre=genre,
                file_path=src if probeFiles else None,
            )
            artistFolder = naming_tokens.render(
                naming.artistFolderFormat, ctx, illegal_replacement=illegal, colon_replacement=colon
            )
            albumFolder = naming_tokens.render(
                naming.albumFolderFormat, ctx, illegal_replacement=illegal, colon_replacement=colon
            )
            trackName = naming_tokens.render(
                trackFormat, ctx, illegal_replacement=illegal, colon_replacement=colon, extension=Path(src).suffix
            )
            entries.append(entry(src, os.path.join(basePath, artistFolder, albumFolder, trackName), position))
        return entries

    return entries


def planManualRename(filePath: str, newName: str) -> str:
    """Target of a manual rename. The file keeps its folder and its extension."""
    return os.path.join(os.path.dirname(filePath), newName + os.path.splitext(filePath)[1])


def planRow(
    mediaType: str,
    row: dict,
    naming: NamingConfig,
    rootPath: Optional[str],
    trackRows: Optional[List[dict]] = None,
    episodeParser: Callable[[str], dict] = _parseEpisode,
) -> List[RenameEntry]:
    """
    Find an item's source files on disk and plan their targets with planItemPaths.
    Reads the disk and never writes to it.
    """
    title = itemTitle(mediaType, row)
    filePath = row.get("file_path")

    def errorEntry(message: str) -> List[RenameEntry]:
        return [
            RenameEntry(
                mediaType=mediaType,
                itemId=row["id"],
                itemTitle=title,
                oldPath=filePath,
                newPath=None,
                status=STATUS_ERROR,
                message=message,
            )
        ]

    if mediaType not in RENAMEABLE_TYPES:
        return []
    if not row.get("has_file") or not filePath:
        return errorEntry("No file recorded for this item")
    if not os.path.exists(filePath):
        return errorEntry("File not found on disk")

    if mediaType == "movie":
        basePath = rootPath or os.path.dirname(os.path.dirname(filePath))
        sourceFiles = [filePath]
    else:
        top = itemTopFolder(filePath, rootPath)
        basePath = rootPath or os.path.dirname(top)
        sourceFiles = walkMedia(
            top, file_types.VIDEO_EXTENSIONS if mediaType in ("show", "anime") else file_types.AUDIO_EXTENSIONS
        )
        if mediaType in ("show", "anime") and os.path.isdir(top):
            # Extras keep their folders and names, so one named like an episode is never renamed into a season.
            sourceFiles = [path for path in sourceFiles if not extras_detection.isExtraUnder(path, top)]
        if not sourceFiles:
            return errorEntry("No media files found in the item folder")

    try:
        return planItemPaths(mediaType, row, naming, basePath, sourceFiles, trackRows, episodeParser)
    except Exception as e:
        return errorEntry(f"Could not build the new name: {e}")


def pathKey(path: str) -> str:
    """Comparison key for a path, matching how the host filesystem treats case."""
    return os.path.normcase(os.path.normpath(path))


def isSameFile(first: str, second: str) -> bool:
    """True when both paths name the same file, as with a case-only rename on a case-insensitive filesystem."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def classifyEntries(
    entries: Iterable[RenameEntry],
    pathExists: Callable[[str], bool] = os.path.exists,
    isSameFile: Callable[[str, str], bool] = isSameFile,
) -> None:
    """
    Set the status of every entry still unclassified. An entry is unchanged when its
    target equals its source. It is a conflict when another entry in the same batch
    has the same target, or when its target already exists on disk as a different
    file. A case-only rename on a case-insensitive filesystem points at the source
    itself and stays a change.
    """
    pending = [e for e in entries if not e.status]
    candidates = []
    for e in pending:
        if os.path.normpath(e.newPath) == os.path.normpath(e.oldPath):
            e.status = STATUS_UNCHANGED
        else:
            candidates.append(e)

    targetCounts = Counter(pathKey(e.newPath) for e in candidates)
    for e in candidates:
        if targetCounts[pathKey(e.newPath)] > 1:
            e.status = STATUS_CONFLICT
            e.message = "Another file in this batch maps to the same target"
        elif pathExists(e.newPath) and not isSameFile(e.oldPath, e.newPath):
            e.status = STATUS_CONFLICT
            e.message = "A file already exists at the target path"
        else:
            e.status = STATUS_CHANGE


def statusCounts(entries: Iterable[RenameEntry]) -> Dict[str, int]:
    counts = Counter(e.status for e in entries)
    return {
        status: counts.get(status, 0) for status in (STATUS_CHANGE, STATUS_UNCHANGED, STATUS_CONFLICT, STATUS_ERROR)
    }


class NamingCache:
    """Per request lookups of profile naming settings and root folder paths."""

    def __init__(self, conn):
        self.conn = conn
        self.profiles: Dict[int, Optional[dict]] = {}
        self.roots: Dict[int, Optional[str]] = {}

    async def naming(self, mediaType: str, profileId: Optional[int]) -> NamingConfig:
        profile = None
        if profileId:
            if profileId not in self.profiles:
                fetched = await self.conn.fetchrow(
                    f"SELECT {PROFILE_NAMING_COLUMNS} FROM media_profiles WHERE id = $1", profileId
                )
                self.profiles[profileId] = dict(fetched) if fetched else None
            profile = self.profiles[profileId]
        return namingFromProfile(mediaType, profile)

    async def rootPath(self, rootFolderId: Optional[int]) -> Optional[str]:
        if not rootFolderId:
            return None
        if rootFolderId not in self.roots:
            self.roots[rootFolderId] = await self.conn.fetchval(
                "SELECT root_path FROM root_folders WHERE id = $1", rootFolderId
            )
        return self.roots[rootFolderId]


async def planRows(conn, mediaType: str, rows: Iterable[dict], cache: Optional[NamingCache] = None) -> List[RowPlan]:
    """Plan every item in rows. Database reads happen here, disk reads run off the event loop."""
    cache = cache or NamingCache(conn)
    plans: List[RowPlan] = []
    for raw in rows:
        row = dict(raw)
        naming = await cache.naming(mediaType, row.get("media_profile_id"))
        rootPath = await cache.rootPath(row.get("root_folder_id"))
        trackRows = None
        if mediaType == "album":
            fetched = await conn.fetch(
                "SELECT disk_number, track_position, title FROM tracks WHERE album_id = $1 "
                "ORDER BY disk_number, track_position",
                row["id"],
            )
            trackRows = [dict(t) for t in fetched]
        if mediaType == "show":
            # Air dates for the {Air Date} token, read here since planning runs off the event loop.
            known = await conn.fetch(
                "SELECT season_number, episode_number, air_date, title FROM episodes WHERE show_id = $1", row["id"]
            )
            row["episode_air_dates"] = {
                (d["season_number"], d["episode_number"]): d["air_date"].isoformat() for d in known if d["air_date"]
            }
            # Titles for the {Episode Title} token, so a rename names a file the way its import did.
            row["episode_titles"] = {
                (d["season_number"], d["episode_number"]): d["title"] for d in known if d["title"]
            }
        episodeTable = media_types.episodeRow(mediaType)
        if episodeTable is not None:
            # The episodes each file is recorded on, so a file covering several keeps its range.
            table, parentColumn = episodeTable
            recorded = await conn.fetch(
                f"SELECT file_path, season_number, episode_number FROM {table} "
                f"WHERE {parentColumn} = $1 AND file_path IS NOT NULL",
                row["id"],
            )
            fileNumbers: Dict[str, List[Tuple[int, int]]] = {}
            for r in recorded:
                fileNumbers.setdefault(r["file_path"], []).append((r["season_number"], r["episode_number"]))
            row["episode_file_numbers"] = fileNumbers
            # A series row records no path, so one of its episode files locates its folder.
            row["file_path"] = next(
                (path for path in fileNumbers if os.path.isfile(path)), next(iter(fileNumbers), None)
            )
            row["has_file"] = bool(fileNumbers)
        entries = await asyncio.to_thread(planRow, mediaType, row, naming, rootPath, trackRows)
        plans.append(RowPlan(mediaType=mediaType, row=row, entries=entries))
    return plans


async def buildPreview(conn, rowsByType: Dict[str, Iterable[dict]]) -> List[RowPlan]:
    """Plan and classify a batch that may span several media types. Writes nothing."""
    cache = NamingCache(conn)
    plans: List[RowPlan] = []
    for mediaType, rows in rowsByType.items():
        plans.extend(await planRows(conn, mediaType, rows, cache))
    allEntries = [e for plan in plans for e in plan.entries]
    await asyncio.to_thread(classifyEntries, allEntries)
    return plans


def _entryKey(mediaType: str, itemId: int, oldPath: str) -> Tuple[str, int, str]:
    return (mediaType, itemId, pathKey(oldPath))


def _moveFile(src: str, dst: str) -> None:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(src, dst)


def _moveMovieExtras(oldFolder: str, newFolder: str, mainFiles: List[str]) -> List[Tuple[str, str]]:
    """
    Move the extras of a movie folder into the folder its renamed main file went to, each keeping
    its path below the folder, with the same move as the main file. A rename on one filesystem
    keeps the file's inode, so a hardlink to a seeding download stays one. An extra whose target
    already exists stays where it is. Returns the (old, new) path of every extra moved.
    """
    moved = []
    for path, *_rest in extras_detection.findExtras(oldFolder, mainFiles, False):
        target = os.path.join(newFolder, os.path.relpath(path, oldFolder))
        if os.path.exists(target):
            print(f"Not moving the extra {path} because {target} already exists")
            continue
        try:
            _moveFile(path, target)
        except OSError as e:
            print(f"Could not move the extra {path} to {target}. {e}")
            continue
        moved.append((path, target))
    return moved


async def _followMovieExtras(conn, plan: "RowPlan", newFilePath: str) -> None:
    """
    Move a renamed movie's extras after its main file when the rename changed its folder, and
    point their extras and media_files rows at the new paths, so resume positions stay. A movie
    whose old folder is a root folder shares it with other titles, and its neighbours stay.
    """
    oldPath = plan.row.get("file_path")
    if not oldPath or not newFilePath:
        return
    oldFolder, newFolder = os.path.dirname(oldPath), os.path.dirname(newFilePath)
    if pathKey(oldFolder) == pathKey(newFolder):
        return
    roots = await library_paths.configuredRoots(conn)
    if library_paths.resolvePath(oldFolder) in roots:
        return
    moved = await asyncio.to_thread(_moveMovieExtras, oldFolder, newFolder, [oldPath, newFilePath])
    for old, new in moved:
        await conn.execute("UPDATE media_extras SET file_path = $2, updated_at = NOW() WHERE file_path = $1", old, new)
        await conn.execute(
            "UPDATE media_files SET file_path = $2, file_name = $3 WHERE file_path = $1",
            old,
            new,
            os.path.basename(new),
        )
    if moved:
        from app.services import jellyfin

        jellyfin.queueLibraryUpdate([old for old, _new in moved], jellyfin.UPDATE_DELETED)
        jellyfin.queueLibraryUpdate([new for _old, new in moved], jellyfin.UPDATE_CREATED)


def _itemFilePathAfter(mediaType: str, entries: List[RenameEntry]) -> Optional[str]:
    """The item's file_path once its moves are done, taken from its first planned file."""
    planned = sorted((e for e in entries if e.newPath), key=lambda e: e.position)
    if not planned:
        return None
    first = planned[0]
    path = first.newPath if first.status in (STATUS_APPLIED, STATUS_UNCHANGED) else first.oldPath
    return os.path.dirname(path) if mediaType == "album" else path


def _removeEmptiedFolders(oldPaths: Iterable[str], roots: Iterable[str]) -> None:
    """
    Remove the folders a rename emptied, such as a show folder whose name changed, and the
    emptied folders above them. Only an empty folder is ever removed, and never a root folder.
    """
    keep = {library_paths.resolvePath(root) for root in roots}
    for folder in sorted({os.path.dirname(path) for path in oldPaths}, key=len, reverse=True):
        while folder and library_paths.resolvePath(folder) not in keep:
            try:
                os.rmdir(folder)
            except OSError:
                break
            folder = os.path.dirname(folder)


async def _followRenamedFile(conn, entry: RenameEntry) -> None:
    """Point the episode rows of a renamed series file, and its stored file row, at the new path."""
    if media_types.episodeRow(entry.mediaType) is not None:
        await episode_files.moveEpisodeFile(conn, entry.mediaType, entry.itemId, entry.oldPath, entry.newPath)
    await conn.execute("DELETE FROM media_files WHERE file_path = $1", entry.newPath)
    await conn.execute(
        "UPDATE media_files SET file_path = $2, file_name = $3, updated_at = NOW() WHERE file_path = $1",
        entry.oldPath,
        entry.newPath,
        os.path.basename(entry.newPath),
    )


async def applyEntries(conn, requested: Iterable[dict]) -> List[RenameEntry]:
    """
    Recompute the plan for every item named in requested and move each requested file
    whose recomputed source and target still match what was previewed. Anything that
    no longer matches is reported as stale, conflicts are never moved, and no file is
    ever deleted. Each requested dict holds mediaType, itemId, oldPath and newPath.
    """
    requestedList = list(requested)
    idsByType: Dict[str, set] = {}
    for ref in requestedList:
        idsByType.setdefault(ref["mediaType"], set()).add(ref["itemId"])

    rowsByType: Dict[str, List[dict]] = {}
    for mediaType, ids in idsByType.items():
        if mediaType not in RENAMEABLE_TYPES:
            continue
        fetched = await conn.fetch(
            f"SELECT * FROM {media_types.BY_KEY[mediaType].table} WHERE id = ANY($1)", list(ids)
        )
        rowsByType[mediaType] = [dict(r) for r in fetched]

    plans = await buildPreview(conn, rowsByType)
    recomputed: Dict[Tuple[str, int, str], RenameEntry] = {}
    for plan in plans:
        for e in plan.entries:
            if e.oldPath:
                recomputed[_entryKey(e.mediaType, e.itemId, e.oldPath)] = e

    results: List[RenameEntry] = []
    touchedItems = set()
    for ref in requestedList:
        current = recomputed.get(_entryKey(ref["mediaType"], ref["itemId"], ref["oldPath"]))
        result = RenameEntry(
            mediaType=ref["mediaType"],
            itemId=ref["itemId"],
            itemTitle=current.itemTitle if current else None,
            oldPath=ref["oldPath"],
            newPath=ref["newPath"],
        )
        results.append(result)
        if current is None:
            result.status = STATUS_STALE
            result.message = "The file is no longer at the previewed path"
            continue
        if not current.newPath or pathKey(current.newPath) != pathKey(ref["newPath"]):
            result.status = STATUS_STALE
            result.message = "The naming format now gives a different target than the preview"
            continue
        if current.status != STATUS_CHANGE:
            result.status = STATUS_STALE if current.status == STATUS_UNCHANGED else current.status
            result.message = current.message or "The file is already at the target path"
            continue
        # The target could have appeared since the batch was classified.
        if os.path.exists(current.newPath) and not isSameFile(current.oldPath, current.newPath):
            current.status = STATUS_CONFLICT
            result.status = STATUS_CONFLICT
            result.message = "A file already exists at the target path"
            continue
        try:
            await asyncio.to_thread(_moveFile, current.oldPath, current.newPath)
            current.status = STATUS_APPLIED
            result.status = STATUS_APPLIED
            touchedItems.add((current.mediaType, current.itemId))
            await _followRenamedFile(conn, current)
        except Exception as e:
            result.status = STATUS_ERROR
            result.message = f"Move failed: {e}"

    movedEntries = [r for r in results if r.status == STATUS_APPLIED]
    if movedEntries:
        roots = await library_paths.configuredRoots(conn)
        await asyncio.to_thread(_removeEmptiedFolders, [r.oldPath for r in movedEntries], roots)
        from app.services import jellyfin

        jellyfin.queueLibraryUpdate([r.oldPath for r in movedEntries], jellyfin.UPDATE_DELETED)
        jellyfin.queueLibraryUpdate([r.newPath for r in movedEntries], jellyfin.UPDATE_CREATED)

    # Point each item at its renamed primary file once all of its moves are done.
    for plan in plans:
        if (plan.mediaType, plan.row["id"]) not in touchedItems:
            continue
        newFilePath = _itemFilePathAfter(plan.mediaType, plan.entries)
        if plan.mediaType == "movie":
            await _followMovieExtras(conn, plan, newFilePath)
        # A series keeps each path on its episode rows, which followed their files as they moved.
        if media_types.episodeRow(plan.mediaType) is not None:
            continue
        if newFilePath and newFilePath != plan.row.get("file_path"):
            await conn.execute(
                f"UPDATE {media_types.BY_KEY[plan.mediaType].table} SET file_path = $1, updated_at = NOW() WHERE id = $2",
                newFilePath,
                plan.row["id"],
            )

    return results
