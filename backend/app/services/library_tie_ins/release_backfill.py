"""
Links library videos imported before release_files existed to the torrent they came from.

The import records the torrent of every video it links, so only older files lack the link
that play while downloading's handoff, the mesh facts about markers and subtitle delays and
file health's blocklisting rely on. This backfill finds it from two sources:
- download_history, whose completed downloads of the file's item, and of its episode for a
  series, are the candidates.
- The files on disk. A candidate's content is looked up by the torrent's title in its save
  path and in the download folder of its root folder. Content holding the library file
  itself through a hardlink proves the candidate, content holding a video of the same size
  supports it, and content without either rules it out.

A file is linked only when exactly one candidate is proven, or supported when none is
proven. When no candidate's content is left on disk, the single remaining candidate is
taken only when the records alone single it out: for an episode, the one download that
lists the episode, and for a movie, the movie's one download or the one whose size equals
the file's. Every other file is left unlinked and counted as ambiguous or unmatched.

A pass walks unlinked files by media_files id with a cursor kept in app_settings, and marks
itself done when it reaches the end, so the job runs once. Running it again is safe, since it
only adds links for files that have none and never replaces a link an import recorded.
"""

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from app.services.app_settings import INTERNAL_CATEGORY
from app.services.hash_blocklist import normalizeHash
from app.services.library_tie_ins.release_files import VIDEO_TYPES

logger = logging.getLogger(__name__)

STATE_KEY = "release_files_backfill_state"
# Files read from the database per query.
BATCH_SIZE = 200
# Files of one torrent's content that are looked at, so a huge folder cannot stall a pass.
MAX_CONTENT_FILES = 5000
# Download history states of a download that finished and was imported.
FINISHED_STATES = ("completed", "removed")

_EPISODE_TABLES = {"show": ("episodes", "show_id"), "anime": ("anime_episodes", "anime_id")}


@dataclass
class Candidate:
    """A finished download of the file's item, with what its content on disk shows."""

    downloadId: int
    infoHash: str
    title: str
    folders: List[str]
    size: Optional[int]
    episodeIds: List[int]
    # None while the content was not found on disk.
    contentFound: Optional[bool] = None
    hardlink: bool = False
    sameSize: bool = False


def emptyState() -> Dict[str, Any]:
    return {"cursor": 0, "done": False, "linked": 0, "ambiguous": 0, "unmatched": 0}


async def loadState(conn) -> Dict[str, Any]:
    raw = await conn.fetchval("SELECT value FROM app_settings WHERE key = $1", STATE_KEY)
    state = emptyState()
    if raw:
        try:
            stored = json.loads(raw)
            if isinstance(stored, dict):
                state.update({key: stored[key] for key in state if key in stored})
        except json.JSONDecodeError:
            pass
    return state


async def saveState(conn, state: Dict[str, Any]) -> None:
    await conn.execute(
        """
        INSERT INTO app_settings (key, value, value_type, is_encrypted, category, description)
        VALUES ($1, $2, 'json', FALSE, $3, 'Progress of linking older library videos to their torrents')
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, category = EXCLUDED.category, updated_at = NOW()
        """,
        STATE_KEY,
        json.dumps(state),
        INTERNAL_CATEGORY,
    )


async def unlinkedFiles(conn, afterId: int, limit: int) -> List[Dict[str, Any]]:
    """Video files past the cursor with no recorded torrent, oldest id first."""
    rows = await conn.fetch(
        """
        SELECT mf.id, mf.file_path, mf.file_size, mf.media_type, mf.media_id
        FROM media_files mf
        WHERE mf.id > $1 AND mf.media_type = ANY($2::text[])
          AND NOT EXISTS (SELECT 1 FROM release_files rf WHERE rf.file_path = mf.file_path)
        ORDER BY mf.id
        LIMIT $3
        """,
        afterId,
        list(VIDEO_TYPES),
        limit,
    )
    return [dict(row) for row in rows]


async def episodeIdsOf(conn, mediaType: str, mediaId: int, filePath: str) -> List[int]:
    """The episodes of a series whose file is this path. Empty for movies."""
    table = _EPISODE_TABLES.get(mediaType)
    if table is None:
        return []
    rows = await conn.fetch(f"SELECT id FROM {table[0]} WHERE {table[1]} = $1 AND file_path = $2", mediaId, filePath)
    return [row["id"] for row in rows]


async def candidateDownloads(conn, mediaType: str, mediaId: int) -> List[Candidate]:
    """Every finished download of the item that names a torrent."""
    rows = await conn.fetch(
        """
        SELECT dh.id, dh.torrent_hash, dh.info_hash, dh.torrent_title, dh.save_path, dh.size,
               dh.episode_id, dh.episode_ids, rf.download_path
        FROM download_history dh
        LEFT JOIN root_folders rf ON rf.id = dh.root_folder_id
        WHERE dh.media_type = $1 AND dh.media_id = $2
          AND dh.completed_at IS NOT NULL AND dh.status = ANY($3::text[])
        ORDER BY dh.id
        """,
        mediaType,
        mediaId,
        list(FINISHED_STATES),
    )
    candidates = []
    for row in rows:
        infoHash = normalizeHash(row["info_hash"]) or normalizeHash(row["torrent_hash"])
        if not infoHash:
            continue
        folders = []
        for folder in (row["save_path"], row["download_path"]):
            if folder and folder not in folders:
                folders.append(folder)
        episodeIds = list(row["episode_ids"] or [])
        if row["episode_id"] and row["episode_id"] not in episodeIds:
            episodeIds.append(row["episode_id"])
        candidates.append(
            Candidate(
                downloadId=row["id"],
                infoHash=infoHash,
                title=row["torrent_title"] or "",
                folders=folders,
                size=row["size"],
                episodeIds=episodeIds,
            )
        )
    return candidates


def _safeName(title: str) -> bool:
    return bool(title) and title not in (".", "..") and "/" not in title and "\\" not in title


class FolderIndex:
    """Entry names of download folders, read once per pass, matched without case."""

    def __init__(self):
        self.entries: Dict[str, Dict[str, str]] = {}

    def lookup(self, folder: str, title: str) -> List[str]:
        """Paths in the folder named like the torrent, as a folder, a file or a file with an extension."""
        if folder not in self.entries:
            names: Dict[str, str] = {}
            try:
                with os.scandir(folder) as scan:
                    for entry in scan:
                        names.setdefault(entry.name.lower(), entry.path)
            except OSError:
                pass
            self.entries[folder] = names
        names = self.entries[folder]
        wanted = title.lower()
        found = [names[wanted]] if wanted in names else []
        for name, path in names.items():
            if name != wanted and os.path.splitext(name)[0] == wanted and path not in found:
                found.append(path)
        return found


def contentFiles(paths: List[str]) -> List[Tuple[int, int, int]]:
    """Size, device and inode of every file under the content paths, up to MAX_CONTENT_FILES."""
    files: List[Tuple[int, int, int]] = []

    def add(path: str) -> None:
        try:
            info = os.stat(path, follow_symlinks=False)
        except OSError:
            return
        files.append((info.st_size, info.st_dev, info.st_ino))

    for path in paths:
        if os.path.isfile(path):
            add(path)
            continue
        for folder, _dirs, names in os.walk(path, followlinks=False):
            for name in names:
                if len(files) >= MAX_CONTENT_FILES:
                    return files
                add(os.path.join(folder, name))
    return files


def inspectCandidates(candidates: List[Candidate], libraryPath: str, index: FolderIndex) -> bool:
    """Fill what each candidate's content shows about the library file. False when the file is missing."""
    try:
        library = os.stat(libraryPath)
    except OSError:
        return False
    for candidate in candidates:
        if not _safeName(candidate.title):
            continue
        paths: List[str] = []
        for folder in candidate.folders:
            paths.extend(path for path in index.lookup(folder, candidate.title) if path not in paths)
        if not paths:
            continue
        files = contentFiles(paths)
        if not files:
            continue
        candidate.contentFound = True
        candidate.hardlink = any(dev == library.st_dev and ino == library.st_ino for _size, dev, ino in files)
        candidate.sameSize = any(size == library.st_size for size, _dev, _ino in files)
    return True


def chooseCandidate(
    candidates: List[Candidate], episodeIds: List[int], fileSize: Optional[int]
) -> Tuple[Optional[Candidate], str]:
    """
    The one download the file came from, with the reason, or None with why none was chosen:
    ambiguous when more than one download fits, unmatched when none does.
    """
    if episodeIds:
        # A download that lists its episodes covers only those. One that lists none may be a
        # pack saved before episodes were recorded, so it stays a candidate.
        candidates = [
            candidate
            for candidate in candidates
            if not candidate.episodeIds or set(candidate.episodeIds) & set(episodeIds)
        ]
    if not candidates:
        return None, "unmatched"
    for proof in ("hardlink", "sameSize"):
        proven = [candidate for candidate in candidates if getattr(candidate, proof)]
        if len(proven) == 1:
            return proven[0], proof
        if len(proven) > 1:
            return None, "ambiguous"
    unknown = [candidate for candidate in candidates if candidate.contentFound is None]
    if len(unknown) > 1:
        return None, "ambiguous"
    if not unknown:
        return None, "unmatched"
    only = unknown[0]
    if episodeIds:
        listing = [candidate for candidate in candidates if set(candidate.episodeIds) & set(episodeIds)]
        if listing == [only]:
            return only, "records"
        return None, "ambiguous"
    if len(candidates) == 1 or (fileSize and only.size == fileSize):
        return only, "records"
    return None, "ambiguous"


async def link(conn, filePath: str, infoHash: str, mediaType: str, mediaId: int) -> bool:
    """Record the torrent of a file unless a link exists already."""
    result = await conn.execute(
        """
        INSERT INTO release_files (file_path, info_hash, media_type, media_id) VALUES ($1, $2, $3, $4)
        ON CONFLICT (file_path) DO NOTHING
        """,
        filePath,
        infoHash,
        mediaType,
        mediaId,
    )
    return result.endswith(" 1")


async def matchFile(conn, file: Dict[str, Any], index: FolderIndex) -> str:
    """Link one file when its torrent is certain. Returns linked, ambiguous, unmatched or missing."""
    candidates = await candidateDownloads(conn, file["media_type"], file["media_id"])
    if not candidates:
        return "unmatched"
    episodeIds = await episodeIdsOf(conn, file["media_type"], file["media_id"], file["file_path"])
    present = await asyncio.to_thread(inspectCandidates, candidates, file["file_path"], index)
    if not present:
        return "missing"
    chosen, reason = chooseCandidate(candidates, episodeIds, file["file_size"])
    if chosen is None:
        return reason
    if await link(conn, file["file_path"], chosen.infoHash, file["media_type"], file["media_id"]):
        logger.info(f"Linked {os.path.basename(file['file_path'])} to torrent {chosen.infoHash[:8]} by {reason}")
    return "linked"


async def runPass(conn, budgetSeconds: float, batchSize: int = BATCH_SIZE) -> Dict[str, Any]:
    """Visit unlinked files from the cursor until the end or the time budget. Does nothing once done."""
    state = await loadState(conn)
    if state["done"]:
        return {"status": "done", **state}
    startTime = time.time()
    index = FolderIndex()
    linkedIds: List[int] = []
    visited = 0
    while time.time() - startTime < budgetSeconds:
        files = await unlinkedFiles(conn, int(state["cursor"]), batchSize)
        if not files:
            state["done"] = True
            break
        for file in files:
            if time.time() - startTime >= budgetSeconds:
                break
            visited += 1
            try:
                outcome = await matchFile(conn, file, index)
            except Exception as error:
                logger.warning(f"Could not link library file {file['id']} to its torrent. {error}")
                outcome = "unmatched"
            if outcome == "linked":
                linkedIds.append(file["id"])
                state["linked"] += 1
            elif outcome == "ambiguous":
                state["ambiguous"] += 1
            else:
                state["unmatched"] += 1
            state["cursor"] = file["id"]
        await saveState(conn, state)
    await saveState(conn, state)
    if linkedIds:
        try:
            from app.services.mesh import markers

            await markers.fillFiles(conn, linkedIds)
        except Exception as error:
            logger.warning(f"Could not fill shared markers for the linked files. {error}")
    return {"status": "done" if state["done"] else "partial", "visited": visited, **state}
