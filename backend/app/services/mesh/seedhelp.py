"""
Seed help for the invite meshes. A release this instance imported into its library and no
longer seeds is seeded again for members, from the library files themselves.

It starts when a member asks who has a torrent this instance has in its library, see
serve.answerWhoHas, and, with the rare choice on, when a member downloads one whose swarm lists
few seeders. It needs its own opt-in, serve on in the same mesh, and runs in invite meshes only.

What it does depends on seed_help_scope:
- present, only torrents still in qBittorrent. A torrent this instance downloaded into its
  library that is still in qBittorrent, complete and stopped is resumed for the member, see
  _startResume. Nothing is ever re-added, so a torrent someone removed stays removed
- library, also re-add from the library, the default. Torrents still in qBittorrent are
  resumed the same way, and a release no longer in qBittorrent is re-added as below

A resumed torrent carries SEED_HELP_TAG while it seeds for members, follows the same guard,
upload cap and stop rule, and is paused again when it ends, with the tag removed so it is
the user's own torrent again. It is never removed, whatever the stop action says.

Re-adding a torrent takes a few passes of the peers task, so it never waits long in one:
- fetching. The public torrent is added from a magnet with only the hash and public trackers,
  with stopCondition MetadataReceived, into qBittorrent's default download folder, never the
  library, so no file data can reach a library folder before the layout is known
- the file list is matched to the library, see planLayout. The release's original download
  folder counts first when every file is still there with its size. Otherwise each file goes
  to the library file of the same size, and the save path becomes their common folder. A
  layout that does not match fails before anything points at the library
- checking. The metadata torrent is removed without its files, the same torrent is added
  again stopped from its exported .torrent with that save path, automatic torrent management
  and the incomplete folder off, its files renamed to the library names, files without a
  library copy skipped, and a recheck forced
- seeding. Only a recheck that finds every wanted piece, 100 percent, starts the torrent. Any
  other result removes it again without deleting a file

Safety rules:
- never a release from a private source, or one whose torrent carries the private flag
- files are never deleted. Every removal passes delete_files false
- every re-added torrent carries SEED_HELP_TAG, and SEED_HELP_PENDING_TAG until its recheck
  passed. Seeding rules, auto-recovery and the import monitor leave both alone, and the VPN
  kill switch stops a pending one without ever starting it again
- a torrent that starts to download, or whose files went missing, is paused at once, so a
  library file that changed is never written to
- at most seed_help_max_torrents re-added torrents at once, whatever the free disk space,
  since they use files that already exist
- re-added torrents upload at most seed_help_upload_cap_gb over UPLOAD_WINDOW_DAYS, then pause.
  A null cap is no cap
- the stop rule, a seeding time or ratio, pauses a torrent, or removes it without its files
  when the stop action is remove. Nothing is ever removed without that setting
- turning seed help, serving or the mesh off cancels what is pending and pauses what seeds,
  and turning it on again resumes those within the caps
"""

import asyncio
import datetime
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import asyncpg

from app.services import file_types, media_types
from app.services.download_clients.base import TorrentState
from app.services.download_clients.qbittorrent import SEED_HELP_PENDING_TAG, SEED_HELP_TAG, rawStatesFor
from app.services.mesh import privacy, reports
from app.services.mesh.records import isInfoHash
from app.services.mesh.verify import STOP_CONDITION, STOP_CONDITION_MIN_WEBAPI
from app.core.clock import utcNowNaive

logger = logging.getLogger("kinora.mesh")

# Waits for each phase before the torrent is removed again without its files.
FETCH_TIMEOUT_SECONDS = 600
CHECK_TIMEOUT_SECONDS = 6 * 3600
# A recheck is read at the earliest this long after it was asked for.
CHECK_SETTLE_SECONDS = 20

# A release that failed, was stopped or was removed is not re-added again for this long.
RETRY_DAYS = 7

# Days the upload cap counts over.
UPLOAD_WINDOW_DAYS = 30

# A swarm with at most this many seeders counts as rare.
RARE_MAX_SEEDERS = 3
RARE_PER_PASS = 5

# Library files looked at per release, and requests started per pass.
MAX_CANDIDATE_FILES = 5000
STARTS_PER_PASS = 2

# A re-added torrent never downloads. qBittorrent counts a limit in bytes per second.
DOWNLOAD_LIMIT = 1024

# qBittorrent states while a torrent checks or moves its files, while it is stopped, and while it is broken.
CHECKING_STATES = rawStatesFor(TorrentState.CHECKING)
STOPPED_STATES = rawStatesFor(TorrentState.PAUSED)
BROKEN_STATES = rawStatesFor(TorrentState.ERROR)

# States a row can be in. Active ones count against the cap on re-added torrents.
ACTIVE_STATES = ("fetching", "checking", "seeding")
PENDING_STATES = ("fetching", "checking")

# The reason of a row that resumes a torrent still in qBittorrent rather than re-adding one.
RESUME_REASON = "resume"

# Files whose name ends in one of these hold the media, so each needs a library copy.
MEDIA_EXTENSIONS = file_types.VIDEO_EXTENSIONS | file_types.AUDIO_EXTENSIONS

VPNKILL_TAG = "vpn-killswitch"

STATE_LABELS = {
    "queued": "Waiting for a free slot",
    "fetching": "Reading the file list from the swarm",
    "checking": "Checking the library files",
    "seeding": "Seeding for members",
    "stopped": "Stopped",
    "off": "Paused while seed help is off",
    "removed": "Removed from qBittorrent, files kept",
    "failed": "Not re-added",
}


class LayoutError(Exception):
    """The torrent's files do not match the library layout, so the torrent is not pointed at it."""


@dataclass
class Layout:
    savePath: str
    # Torrent file index to its new path relative to savePath, for files whose name changes.
    renames: Dict[int, str] = field(default_factory=dict)
    # Torrent file indexes without a library copy, skipped so they are never written.
    skipped: List[int] = field(default_factory=list)
    source: str = "library"

    def asJson(self) -> Dict[str, Any]:
        return {
            "save_path": self.savePath,
            "renames": {str(k): v for k, v in self.renames.items()},
            "skipped": self.skipped,
            "source": self.source,
        }


def _isMedia(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in MEDIA_EXTENSIONS


def _fileSize(path: str) -> Optional[int]:
    try:
        return os.stat(path).st_size if os.path.isfile(path) else None
    except OSError:
        return None


def _torrentFiles(files: List[Dict[str, Any]]) -> List[Tuple[int, str, int]]:
    """(index, relative path, size) for each torrent file, refusing a path that could leave the save path."""
    found = []
    for position, entry in enumerate(files):
        name = str(entry.get("name") or "")
        index = entry.get("index", position)
        size = entry.get("size")
        parts = name.replace("\\", "/").split("/")
        if not name or os.path.isabs(name) or any(p in ("", ".", "..") for p in parts):
            raise LayoutError("the torrent names a file path outside its folder")
        if not isinstance(size, int) or size < 0 or not isinstance(index, int):
            raise LayoutError("the torrent's file list is incomplete")
        found.append((index, "/".join(parts), size))
    if not found:
        raise LayoutError("the torrent has no files")
    return found


def planLayout(
    files: List[Dict[str, Any]], candidates: List[Tuple[str, int]], originalSavePath: Optional[str] = None
) -> Layout:
    """
    Where the torrent's files are in the library. The original download folder counts first
    when every file is there with its size. Otherwise each file goes to the one library file of
    the same size, preferring the same extension, and each library file is used once. Media
    files must all have a copy, other files without one are skipped. Raises LayoutError.
    """
    entries = _torrentFiles(files)
    if originalSavePath and os.path.isdir(originalSavePath):
        if all(_fileSize(os.path.join(originalSavePath, name)) == size for _i, name, size in entries):
            return Layout(os.path.normpath(originalSavePath), source="download")

    bySize: Dict[int, List[str]] = {}
    for path, size in candidates:
        bySize.setdefault(size, []).append(os.path.normpath(path))
    used: Set[str] = set()
    targets: Dict[int, str] = {}
    skipped: List[int] = []
    for index, name, size in sorted(entries, key=lambda e: -e[2]):
        options = [p for p in bySize.get(size, []) if p not in used]
        extension = os.path.splitext(name)[1].lower()
        sameExtension = [p for p in options if os.path.splitext(p)[1].lower() == extension]
        options = sameExtension or ([] if _isMedia(name) else options)
        if len(options) > 1:
            sameName = [p for p in options if os.path.basename(p) == os.path.basename(name)]
            options = sameName if len(sameName) == 1 else []
        if len(options) == 1 and size > 0:
            targets[index] = options[0]
            used.add(options[0])
        elif _isMedia(name):
            raise LayoutError(f"the media file {os.path.basename(name)} has no single library copy of its size")
        else:
            skipped.append(index)
    if not targets:
        raise LayoutError("no file of the torrent has a library copy")
    savePath = os.path.commonpath([os.path.dirname(p) for p in targets.values()])
    names = {index: name for index, name, _size in entries}
    renames: Dict[int, str] = {}
    for index, target in targets.items():
        relative = os.path.relpath(target, savePath).replace(os.sep, "/")
        if relative.startswith("../") or relative == "..":
            raise LayoutError("a library copy lies outside the common folder")
        if relative == names[index]:
            continue
        own = os.path.join(savePath, names[index])
        if os.path.lexists(own):
            # A file already at the torrent's own name would be renamed over the library copy.
            try:
                same = os.path.samefile(own, target)
            except OSError:
                same = False
            if not same:
                raise LayoutError(f"a different file already sits at {names[index]} in the library folder")
            continue
        renames[index] = relative
    return Layout(savePath, renames, sorted(skipped))


# Library lookups


async def libraryHashes(conn: asyncpg.Connection, hashes: List[str], policy, meshId: Optional[int]) -> Set[str]:
    """
    The hashes this instance imported into its library, that privacy allows in the mesh and
    that no private source listed. The caller leaves out the ones qBittorrent has.
    """
    hashes = sorted({h.lower() for h in hashes if isInfoHash(h.lower())})
    if not hashes:
        return set()
    rows = await conn.fetch(
        """
        SELECT DISTINCT LOWER(COALESCE(info_hash, torrent_hash)) AS h, indexer FROM download_history
        WHERE LOWER(COALESCE(info_hash, torrent_hash)) = ANY($1::text[]) AND status IN ('completed', 'imported')
        """,
        hashes,
    )
    private = {r["h"] for r in rows if privacy._isPrivate(policy, r["indexer"] or "")}
    shareable = await privacy.shareableHashes(conn, [r["h"] for r in rows], policy, meshId)
    return {r["h"] for r in rows if r["h"] in shareable and r["h"] not in private}


async def _historyRow(conn: asyncpg.Connection, infoHash: str) -> Optional[asyncpg.Record]:
    return await conn.fetchrow(
        """
        SELECT media_type, media_id, episode_ids, save_path, torrent_title, indexer, magnet_link, size
        FROM download_history
        WHERE LOWER(COALESCE(info_hash, torrent_hash)) = $1 AND status IN ('completed', 'imported')
        ORDER BY completed_at DESC NULLS LAST LIMIT 1
        """,
        infoHash,
    )


async def libraryPaths(conn: asyncpg.Connection, history: Any) -> List[str]:
    """The library file paths Kinora recorded for the item a download was imported for."""
    mediaType, mediaId = history["media_type"], history["media_id"]
    paths: List[str] = []
    if mediaType == "movie":
        paths += [r["file_path"] for r in await conn.fetch("SELECT file_path FROM movies WHERE id = $1", mediaId)]
    elif mediaType in ("show", "anime"):
        table, parent = media_types.episodeRow(mediaType)
        episodeIds = list(history["episode_ids"] or [])
        rows = await conn.fetch(
            f"SELECT file_path FROM {table} WHERE {parent} = $1 AND file_path IS NOT NULL "
            "AND (cardinality($2::int[]) = 0 OR id = ANY($2::int[]))",
            mediaId,
            episodeIds,
        )
        paths += [r["file_path"] for r in rows]
    elif mediaType in ("album", "music"):
        paths += [
            r["file_path"]
            for r in await conn.fetch(
                "SELECT file_path FROM tracks WHERE album_id = $1 AND file_path IS NOT NULL", mediaId
            )
        ]
    paths += [
        r["file_path"]
        for r in await conn.fetch(
            "SELECT file_path FROM media_files WHERE media_type = $1 AND media_id = $2", mediaType, mediaId
        )
    ]
    return [p for p in dict.fromkeys(paths) if p]


def candidateFiles(paths: Iterable[str]) -> List[Tuple[str, int]]:
    """Every file in the folders of the item's library files and one level below them, with its size."""
    folders = sorted({os.path.dirname(os.path.normpath(p)) for p in paths if p})
    found: Dict[str, int] = {}
    for folder in folders:
        for current in [folder] + _subfolders(folder):
            try:
                names = os.listdir(current)
            except OSError:
                continue
            for name in names:
                path = os.path.join(current, name)
                size = _fileSize(path)
                if size is not None:
                    found[path] = size
                if len(found) >= MAX_CANDIDATE_FILES:
                    return list(found.items())
    return list(found.items())


def _subfolders(folder: str) -> List[str]:
    try:
        return [os.path.join(folder, n) for n in os.listdir(folder) if os.path.isdir(os.path.join(folder, n))]
    except OSError:
        return []


# Requests


async def request(conn: asyncpg.Connection, infoHash: str, meshId: int, key: Optional[str], reason: str) -> bool:
    """
    Queue a release to be re-added. True when it is queued or already being re-added, false
    when it failed, stopped or was removed within RETRY_DAYS.
    """
    row = await conn.fetchrow(
        """
        INSERT INTO mesh_seed_help (info_hash, mesh_id, requested_by, reason, state, detail, requested_at, updated_at)
        VALUES ($1, $2, $3, $4, 'queued', $5, (NOW() AT TIME ZONE 'UTC'), (NOW() AT TIME ZONE 'UTC'))
        ON CONFLICT (info_hash) DO UPDATE SET
            mesh_id = EXCLUDED.mesh_id, requested_by = EXCLUDED.requested_by, reason = EXCLUDED.reason,
            state = 'queued', detail = EXCLUDED.detail, requested_at = (NOW() AT TIME ZONE 'UTC'), updated_at = (NOW() AT TIME ZONE 'UTC'),
            started_at = NULL, seeding_at = NULL, ended_at = NULL, layout = NULL, save_path = NULL,
            uploaded = 0, uploaded_base = 0
        WHERE mesh_seed_help.state IN ('failed', 'removed', 'stopped')
          AND mesh_seed_help.updated_at < (NOW() AT TIME ZONE 'UTC') - make_interval(days => $6)
        RETURNING state
        """,
        infoHash,
        meshId,
        key,
        reason,
        STATE_LABELS["queued"],
        RETRY_DAYS,
    )
    if row:
        return True
    state = await conn.fetchval("SELECT state FROM mesh_seed_help WHERE info_hash = $1", infoHash)
    return state in ("queued", "off") + ACTIVE_STATES


async def _setState(
    conn: asyncpg.Connection, infoHash: str, state: str, detail: Optional[str] = None, **extra
) -> None:
    assignments = ["state = $2", "detail = $3", "updated_at = (NOW() AT TIME ZONE 'UTC')"]
    values: List[Any] = [infoHash, state, detail or STATE_LABELS[state]]
    for column, value in extra.items():
        if column == "layout":
            values.append(json.dumps(value))
            assignments.append(f"{column} = ${len(values)}::text::jsonb")
            continue
        values.append(value)
        assignments.append(f"{column} = ${len(values)}")
    if state in ("stopped", "off", "removed", "failed"):
        assignments.append("ended_at = (NOW() AT TIME ZONE 'UTC')")
    await conn.execute(f"UPDATE mesh_seed_help SET {', '.join(assignments)} WHERE info_hash = $1", *values)
    if state in ("seeding", "stopped", "removed", "failed"):
        from app.services.mesh.membership import logActivity

        row = await conn.fetchrow("SELECT title, reason FROM mesh_seed_help WHERE info_hash = $1", infoHash)
        name = (row["title"] if row else None) or infoHash[:8]
        resumed = bool(row) and row["reason"] == RESUME_REASON
        text = {
            "seeding": (
                f"Resumed {name} in qBittorrent to seed it for members"
                if resumed
                else f"Seeding {name} again for members from the library files"
            ),
            "stopped": f"Stopped seeding {name} for members. {detail or ''}".strip(),
            "removed": f"Removed {name} from qBittorrent and kept its files. {detail or ''}".strip(),
            "failed": f"Did not re-add {name} for members. {detail or ''}".strip(),
        }[state]
        await logActivity(conn, None, "system", text, "seed.help")


# The pass


def _rawState(torrent: Any) -> str:
    return getattr(torrent, "raw_state", None) or ""


def _isWriting(torrent: Any) -> bool:
    """
    Whether a re-added torrent is downloading, which would write into the library files. An
    incomplete torrent queued for a download slot counts, since it starts writing once one frees.
    """
    raw = _rawState(torrent)
    if raw in STOPPED_STATES or raw in CHECKING_STATES:
        return False
    if (torrent.download_speed or 0) > 0:
        return True
    if torrent.state == TorrentState.QUEUED:
        return float(torrent.progress or 0) < 1.0
    return torrent.state == TorrentState.DOWNLOADING


async def _remove(client: Any, torrent: Any) -> None:
    """Remove a torrent this module added. Files are never deleted."""
    try:
        await client.pause_torrent(torrent.hash)
    except Exception:
        pass
    await client.delete_torrent(torrent.hash, delete_files=False)


async def _pause(client: Any, torrent: Any) -> None:
    try:
        await client.pause_torrent(torrent.hash)
    except Exception as e:
        logger.warning(f"Could not pause the re-added torrent {torrent.hash[:8]}. {e}")


def _isResume(row: Any) -> bool:
    return row["reason"] == RESUME_REASON


async def _handBack(client: Any, torrent: Any, pause: bool = True) -> None:
    """End seeding a resumed torrent. It is paused and loses the seed help tag, so it is the user's own again."""
    if pause:
        await _pause(client, torrent)
    try:
        await client.remove_tags(torrent.hash, [SEED_HELP_TAG])
    except Exception as e:
        logger.warning(f"Could not remove the seed help tag from {torrent.hash[:8]}. {e}")


async def _end(client: Any, row: Any, torrent: Any) -> None:
    """Pause a torrent seed help ends, handing a resumed one back to the user."""
    if _isResume(row):
        await _handBack(client, torrent)
    else:
        await _pause(client, torrent)


def scopeOf(settings) -> str:
    """present or library, see the module docstring."""
    scope = settings.get("seed_help_scope")
    return scope if scope in reports.SEED_HELP_SCOPES else "library"


def resumeRefusal(torrent: Any) -> Optional[str]:
    """Why a torrent still in qBittorrent may not be resumed for a member, or None when it may."""
    from app.services.download_clients.qbittorrent import METADATA_CHECK_TAG

    tags = set(torrent.tags or [])
    if tags & {METADATA_CHECK_TAG, SEED_HELP_PENDING_TAG, SEED_HELP_TAG}:
        return "Seed help or a mesh check already uses this torrent"
    if VPNKILL_TAG in tags:
        return "The VPN kill switch stopped it"
    if float(torrent.progress or 0) < 1.0:
        return "It is not complete in qBittorrent"
    if _rawState(torrent) not in STOPPED_STATES:
        return "It is not stopped in qBittorrent"
    return None


def _magnet(infoHash: str, stored: Optional[str]) -> str:
    from app.services.mesh.verify import checkMagnet

    return checkMagnet(infoHash, stored)


async def _waitGone(client: Any, infoHash: str, tries: int = 20) -> bool:
    import asyncio

    for _ in range(tries):
        if await client.get_torrent(infoHash) is None:
            return True
        await asyncio.sleep(0.5)
    return False


async def _waitPresent(client: Any, infoHash: str, tries: int = 20) -> Optional[Any]:
    import asyncio

    for _ in range(tries):
        torrent = await client.get_torrent(infoHash)
        if torrent is not None:
            return torrent
        await asyncio.sleep(0.5)
    return None


def _seconds(since: Optional[datetime.datetime]) -> float:
    if since is None:
        return 0.0
    return (utcNowNaive() - since).total_seconds()


async def _uploadedInWindow(conn: asyncpg.Connection) -> int:
    return int(
        await conn.fetchval(
            "SELECT COALESCE(SUM(uploaded), 0) FROM mesh_seed_help "
            "WHERE seeding_at IS NOT NULL AND seeding_at > (NOW() AT TIME ZONE 'UTC') - make_interval(days => $1)",
            UPLOAD_WINDOW_DAYS,
        )
    )


def _capBytes(settings) -> Optional[int]:
    """The upload cap over the window in bytes, or None when the cap is null and nothing caps it."""
    cap = settings.get("seed_help_upload_cap_gb")
    return None if cap is None else int(cap) * 1024**3


def overUploadCap(uploaded: int, capBytes: Optional[int]) -> bool:
    return capBytes is not None and uploaded >= capBytes


async def _allowedIn(settings, overrides, meshId: Optional[int]) -> bool:
    return (
        meshId is not None
        and reports.modeIn(settings, overrides, "serve", meshId)
        and reports.modeIn(settings, overrides, "seedhelp", meshId)
    )


async def _start(
    conn: asyncpg.Connection, client: Any, row: Any, policy, settings, overrides, present: Set[str]
) -> str:
    """Begin re-adding one queued release. Returns the new state."""
    infoHash = row["info_hash"]
    if not await _allowedIn(settings, overrides, row["mesh_id"]):
        await _setState(conn, infoHash, "failed", "Seed help is off in the mesh that asked for it")
        return "failed"
    if infoHash in present:
        await _setState(conn, infoHash, "failed", "qBittorrent already has this torrent")
        return "failed"
    if infoHash not in await libraryHashes(conn, [infoHash], policy, row["mesh_id"]):
        await _setState(conn, infoHash, "failed", "It is not a release from a shared source in the library")
        return "failed"
    history = await _historyRow(conn, infoHash)
    if history is None or not await libraryPaths(conn, history):
        await _setState(conn, infoHash, "failed", "The library has no files recorded for it")
        return "failed"
    version = await client.webapi_version()
    if version is None or version < STOP_CONDITION_MIN_WEBAPI:
        await _setState(conn, infoHash, "failed", "qBittorrent is too old to read a file list before downloading")
        return "failed"
    stored = history["magnet_link"] or await conn.fetchval(
        "SELECT magnet_link FROM releases WHERE info_hash = $1 AND magnet_link IS NOT NULL LIMIT 1", infoHash
    )
    await _setState(conn, infoHash, "fetching", title=history["torrent_title"], size=history["size"])
    await conn.execute(
        "UPDATE mesh_seed_help SET started_at = (NOW() AT TIME ZONE 'UTC') WHERE info_hash = $1", infoHash
    )
    try:
        await client.add_torrent(
            _magnet(infoHash, stored),
            tags=[SEED_HELP_TAG, SEED_HELP_PENDING_TAG],
            known_hash=infoHash,
            stop_condition=STOP_CONDITION,
        )
    except Exception as e:
        await _setState(conn, infoHash, "failed", f"qBittorrent did not take the torrent. {type(e).__name__}")
        return "failed"
    return "fetching"


async def _startResume(
    conn: asyncpg.Connection, client: Any, row: Any, policy, settings, overrides, torrent: Any
) -> str:
    """Resume one queued torrent that is still in qBittorrent, for a member. Nothing is re-added. Returns the new state."""
    infoHash = row["info_hash"]
    if not await _allowedIn(settings, overrides, row["mesh_id"]):
        await _setState(conn, infoHash, "failed", "Seed help is off in the mesh that asked for it")
        return "failed"
    if torrent is None:
        await _setState(conn, infoHash, "failed", "The torrent is no longer in qBittorrent")
        return "failed"
    refusal = resumeRefusal(torrent)
    if refusal:
        await _setState(conn, infoHash, "failed", refusal)
        return "failed"
    if infoHash not in await libraryHashes(conn, [infoHash], policy, row["mesh_id"]):
        await _setState(conn, infoHash, "failed", "It is not a release from a shared source in the library")
        return "failed"
    properties = await client.get_torrent_properties(torrent.hash)
    if properties.get("is_private") is not False:
        if properties.get("is_private") is True:
            await privacy.markPrivateTorrent(conn, infoHash)
            await _setState(conn, infoHash, "failed", "The torrent carries the private flag")
        else:
            await _setState(conn, infoHash, "failed", "qBittorrent could not say whether the torrent is private")
        return "failed"
    history = await _historyRow(conn, infoHash)
    try:
        await client.set_tags(torrent.hash, [SEED_HELP_TAG])
        await client.resume_torrent(torrent.hash)
    except Exception as e:
        await _handBack(client, torrent)
        await _setState(conn, infoHash, "failed", f"qBittorrent did not resume the torrent. {type(e).__name__}")
        return "failed"
    await _setState(
        conn,
        infoHash,
        "seeding",
        title=(history["torrent_title"] if history else None) or torrent.name,
        size=int(torrent.size or 0) or (history["size"] if history else None),
        save_path=torrent.save_path,
        uploaded_base=int(torrent.uploaded or 0),
        uploaded=0,
    )
    await conn.execute(
        "UPDATE mesh_seed_help SET started_at = (NOW() AT TIME ZONE 'UTC'), seeding_at = (NOW() AT TIME ZONE 'UTC') WHERE info_hash = $1",
        infoHash,
    )
    return "seeding"


async def _finishFetching(conn: asyncpg.Connection, client: Any, row: Any, torrent: Any) -> str:
    """Point the torrent at the library once its file list is known. Returns the new state."""
    from app.services.torrent_validator import TorrentValidator

    infoHash = row["info_hash"]
    if torrent is None:
        await _setState(conn, infoHash, "failed", "The torrent left qBittorrent before its file list arrived")
        return "failed"
    if (torrent.downloaded or 0) > 0:
        await _remove(client, torrent)
        await _setState(conn, infoHash, "failed", "The torrent started to receive data, so it was removed")
        return "failed"
    if not TorrentValidator().is_metadata_ready(torrent):
        if _seconds(row["started_at"]) >= FETCH_TIMEOUT_SECONDS:
            await _remove(client, torrent)
            await _setState(conn, infoHash, "failed", "The file list could not be read from the swarm")
            return "failed"
        return "fetching"
    properties = await client.get_torrent_properties(torrent.hash)
    if properties.get("is_private") is not False:
        await _remove(client, torrent)
        if properties.get("is_private") is True:
            await privacy.markPrivateTorrent(conn, infoHash)
            await _setState(conn, infoHash, "failed", "The torrent carries the private flag")
        else:
            await _setState(conn, infoHash, "failed", "qBittorrent could not say whether the torrent is private")
        return "failed"
    history = await _historyRow(conn, infoHash)
    try:
        if history is None:
            raise LayoutError("the download is no longer in the history")
        files = await client.get_torrent_files(torrent.hash)
        paths = await libraryPaths(conn, history)
        # Reading the library files touches the disk once per file, so it runs in a worker thread.
        candidates = await asyncio.to_thread(candidateFiles, paths)
        layout = planLayout(files, candidates, history["save_path"])
    except LayoutError as e:
        await _remove(client, torrent)
        await _setState(conn, infoHash, "failed", f"The library layout does not match, {e}")
        return "failed"
    try:
        exported = await client.export_torrent(torrent.hash)
    except Exception as e:
        await _remove(client, torrent)
        await _setState(conn, infoHash, "failed", f"qBittorrent could not export the torrent. {type(e).__name__}")
        return "failed"
    await _remove(client, torrent)
    if not await _waitGone(client, infoHash):
        await _setState(conn, infoHash, "failed", "qBittorrent did not remove the file list torrent in time")
        return "failed"
    try:
        await client.add_torrent_file(
            exported, save_path=layout.savePath, tags=[SEED_HELP_TAG, SEED_HELP_PENDING_TAG], stopped=True
        )
        added = await _waitPresent(client, infoHash)
        if added is None:
            raise RuntimeError("the torrent did not appear")
        await client.set_download_limit(added.hash, DOWNLOAD_LIMIT)
        for index, newPath in sorted(layout.renames.items()):
            oldPath = next(str(f.get("name")) for p, f in enumerate(files) if f.get("index", p) == index)
            await client.rename_file(added.hash, oldPath, newPath)
        if layout.skipped:
            await client.set_file_priority(added.hash, layout.skipped, 0)
        await client.recheck_torrent(added.hash)
    except Exception as e:
        present = await client.get_torrent(infoHash)
        if present is not None:
            await _remove(client, present)
        await _setState(conn, infoHash, "failed", f"qBittorrent did not take the library layout. {e}")
        return "failed"
    await _setState(conn, infoHash, "checking", save_path=layout.savePath, layout=layout.asJson())
    await conn.execute(
        "UPDATE mesh_seed_help SET started_at = (NOW() AT TIME ZONE 'UTC') WHERE info_hash = $1", infoHash
    )
    return "checking"


async def _finishChecking(conn: asyncpg.Connection, client: Any, row: Any, torrent: Any) -> str:
    """Start seeding after a recheck that found every wanted piece, or remove the torrent. Returns the new state."""
    infoHash = row["info_hash"]
    if torrent is None:
        await _setState(conn, infoHash, "failed", "The torrent left qBittorrent during its recheck")
        return "failed"
    raw = _rawState(torrent)
    if _isWriting(torrent):
        await _remove(client, torrent)
        await _setState(conn, infoHash, "failed", "The torrent started before its recheck passed, so it was removed")
        return "failed"
    if raw in CHECKING_STATES or _seconds(row["started_at"]) < CHECK_SETTLE_SECONDS:
        if _seconds(row["started_at"]) >= CHECK_TIMEOUT_SECONDS:
            await _remove(client, torrent)
            await _setState(conn, infoHash, "failed", "The recheck did not finish in time")
            return "failed"
        return "checking"
    progress = float(torrent.progress or 0)
    if progress < 1.0 or raw in BROKEN_STATES:
        await _remove(client, torrent)
        await _setState(
            conn, infoHash, "failed", f"The recheck found {progress * 100:.1f} percent of the data, so it was removed"
        )
        return "failed"
    expected = os.path.normpath(row["save_path"] or "")
    if torrent.save_path and os.path.normpath(torrent.save_path) != expected:
        await _remove(client, torrent)
        await _setState(conn, infoHash, "failed", "qBittorrent moved the torrent away from the library folder")
        return "failed"
    await client.remove_tags(torrent.hash, [SEED_HELP_PENDING_TAG])
    await client.resume_torrent(torrent.hash)
    await _setState(conn, infoHash, "seeding", uploaded_base=int(torrent.uploaded or 0), uploaded=0)
    await conn.execute(
        "UPDATE mesh_seed_help SET seeding_at = (NOW() AT TIME ZONE 'UTC') WHERE info_hash = $1", infoHash
    )
    return "seeding"


async def _guard(conn: asyncpg.Connection, client: Any, row: Any, torrent: Any) -> Optional[str]:
    """Pause a re-added torrent that started to download or lost its files. Returns the new state when it changed."""
    infoHash = row["info_hash"]
    if torrent is None:
        if row["state"] in ACTIVE_STATES + ("off", "stopped"):
            await _setState(conn, infoHash, "removed", "The torrent left qBittorrent")
            return "removed"
        return None
    if VPNKILL_TAG in (torrent.tags or []):
        return None
    if _isWriting(torrent) or _rawState(torrent) in BROKEN_STATES:
        await _end(client, row, torrent)
        if row["state"] == "seeding":
            await _setState(
                conn,
                infoHash,
                "stopped",
                "The library files changed or went missing, so the torrent was paused before it could write to them",
            )
            return "stopped"
    return None


async def _seedingRules(
    conn: asyncpg.Connection, client: Any, row: Any, torrent: Any, settings, overCap: bool
) -> Optional[str]:
    """Apply the upload cap and the stop rule to a seeding torrent. Returns the new state when it changed."""
    infoHash = row["info_hash"]
    uploaded = max(int(torrent.uploaded or 0) - int(row["uploaded_base"] or 0), int(row["uploaded"] or 0), 0)
    await conn.execute("UPDATE mesh_seed_help SET uploaded = $2 WHERE info_hash = $1", infoHash, uploaded)
    if VPNKILL_TAG in (torrent.tags or []):
        return None
    if _rawState(torrent) in STOPPED_STATES:
        if _isResume(row):
            await _handBack(client, torrent, pause=False)
        await _setState(conn, infoHash, "stopped", "Paused in qBittorrent")
        return "stopped"
    if overCap:
        await _end(client, row, torrent)
        await _setState(conn, infoHash, "stopped", "The upload cap for re-added torrents was reached")
        return "stopped"
    hours = settings.get("seed_help_stop_hours")
    ratio = settings.get("seed_help_stop_ratio")
    size = int(row["size"] or torrent.size or 0)
    reason = None
    if hours and _seconds(row["seeding_at"]) >= hours * 3600:
        reason = f"It seeded for the {hours} hour stop rule"
    elif ratio and size > 0 and uploaded / size >= ratio:
        reason = f"It reached the ratio {ratio:g} stop rule"
    if reason is None:
        return None
    # A resumed torrent was the user's before seed help took it, so it is only ever paused.
    if settings.get("seed_help_stop_action") == "remove" and not _isResume(row):
        await _remove(client, torrent)
        await _setState(conn, infoHash, "removed", reason)
        return "removed"
    await _end(client, row, torrent)
    await _setState(conn, infoHash, "stopped", reason)
    return "stopped"


async def _queueRare(
    conn: asyncpg.Connection, settings, overrides, policy, selfKey: str, byHash: Dict[str, Any]
) -> int:
    """
    Queue releases members download from thin swarms that this instance has in its library. One
    still in qBittorrent is resumed, and one that is not is re-added when the scope is library.
    """
    rows = await conn.fetch(
        """
        SELECT DISTINCT ON (h.info_hash) h.mesh_id, h.author_key, h.info_hash FROM mesh_have h
        JOIN mesh_members mm ON mm.mesh_id = h.mesh_id AND mm.public_key = h.author_key AND mm.revoked_at IS NULL
        JOIN meshes m ON m.id = h.mesh_id AND m.is_enabled
        WHERE h.state = 'downloading' AND h.expires_at > (NOW() AT TIME ZONE 'UTC') AND h.author_key <> $1
          AND NOT EXISTS (SELECT 1 FROM mesh_seed_help s WHERE s.info_hash = h.info_hash)
          AND COALESCE((SELECT MAX(r.seeders) FROM releases r WHERE r.info_hash = h.info_hash), $2 + 1) <= $2
        ORDER BY h.info_hash, h.mesh_id LIMIT 200
        """,
        selfKey,
        RARE_MAX_SEEDERS,
    )
    reAdd = scopeOf(settings) == "library"
    candidates: Dict[int, List[Any]] = {}
    for row in rows:
        torrent = byHash.get(row["info_hash"])
        if torrent is not None and resumeRefusal(torrent):
            continue
        if torrent is None and not reAdd:
            continue
        if await _allowedIn(settings, overrides, row["mesh_id"]):
            candidates.setdefault(row["mesh_id"], []).append(row)
    queued = 0
    for meshId, meshRows in sorted(candidates.items()):
        inLibrary = await libraryHashes(conn, [r["info_hash"] for r in meshRows], policy, meshId)
        for row in meshRows:
            if queued >= RARE_PER_PASS:
                return queued
            if row["info_hash"] not in inLibrary:
                continue
            reason = RESUME_REASON if row["info_hash"] in byHash else "rare"
            if await request(conn, row["info_hash"], row["mesh_id"], row["author_key"], reason):
                queued += 1
    return queued


async def runPass(
    conn: asyncpg.Connection, client: Any, torrents: List[Any], settings, overrides, selfKey: Optional[str]
) -> Dict[str, Any]:
    """
    One pass over the re-added and resumed torrents. The guard runs whatever the switches say,
    so a torrent that would write into the library is paused even while the mesh is off. A
    resumed torrent handed back to the user is no longer guarded.
    """
    result: Dict[str, Any] = {"started": 0, "seeding": 0, "failed": 0, "stopped": 0}
    rows = await conn.fetch(
        "SELECT * FROM mesh_seed_help WHERE state IN ('queued', 'fetching', 'checking', 'seeding', 'stopped', 'off')"
    )
    on = (
        bool(selfKey)
        and reports.modeAnywhere(settings, overrides, "seedhelp")
        and reports.modeAnywhere(settings, overrides, "serve")
    )
    if not rows and not on:
        return result
    byHash = {(t.hash or "").lower(): t for t in torrents}
    present = set(byHash)

    for row in rows:
        if row["state"] in ("seeding", "stopped", "off") and not (_isResume(row) and row["state"] == "stopped"):
            changed = await _guard(conn, client, row, byHash.get(row["info_hash"]))
            if changed:
                result["stopped"] += 1
    rows = await conn.fetch(
        "SELECT * FROM mesh_seed_help WHERE state IN ('queued', 'fetching', 'checking', 'seeding', 'off')"
    )

    if not on:
        for row in rows:
            torrent = byHash.get(row["info_hash"])
            if row["state"] in PENDING_STATES:
                if torrent is not None:
                    await _remove(client, torrent)
                await _setState(conn, row["info_hash"], "failed", "Seed help was turned off")
            elif row["state"] == "queued":
                await _setState(conn, row["info_hash"], "failed", "Seed help was turned off")
            elif row["state"] == "seeding" and torrent is not None and _isResume(row):
                await _handBack(client, torrent)
                await _setState(conn, row["info_hash"], "stopped", "Seed help was turned off")
            elif row["state"] == "seeding" and torrent is not None:
                await _pause(client, torrent)
                await _setState(conn, row["info_hash"], "off")
        return result

    policy = await privacy.sharingPolicy(conn)
    limit = int(settings.get("seed_help_max_torrents") or 0)
    overCap = overUploadCap(await _uploadedInWindow(conn), _capBytes(settings))

    for row in rows:
        torrent = byHash.get(row["info_hash"])
        state = row["state"]
        if state == "fetching":
            state = await _finishFetching(conn, client, row, torrent)
        elif state == "checking":
            state = await _finishChecking(conn, client, row, torrent)
        elif state == "seeding" and torrent is not None:
            if not await _allowedIn(settings, overrides, row["mesh_id"]) and _isResume(row):
                await _handBack(client, torrent)
                await _setState(conn, row["info_hash"], "stopped", "Seed help was turned off in its mesh")
                state = "stopped"
            elif not await _allowedIn(settings, overrides, row["mesh_id"]):
                await _pause(client, torrent)
                await _setState(conn, row["info_hash"], "off", "Paused while seed help is off in its mesh")
                state = "off"
            else:
                state = await _seedingRules(conn, client, row, torrent, settings, overCap) or state
        result["failed"] += state == "failed"
        result["seeding"] += state == "seeding"

    active = await conn.fetchval(
        "SELECT COUNT(*) FROM mesh_seed_help WHERE state = ANY($1::text[])", list(ACTIVE_STATES)
    )
    for row in await conn.fetch("SELECT * FROM mesh_seed_help WHERE state = 'off' ORDER BY seeding_at"):
        torrent = byHash.get(row["info_hash"])
        if active >= limit or overCap or torrent is None or not await _allowedIn(settings, overrides, row["mesh_id"]):
            continue
        await client.resume_torrent(torrent.hash)
        await _setState(conn, row["info_hash"], "seeding")
        active += 1

    if settings.get("seed_help_rare") and selfKey:
        result["rare"] = await _queueRare(conn, settings, overrides, policy, selfKey, byHash)

    queued = await conn.fetch("SELECT * FROM mesh_seed_help WHERE state = 'queued'")
    if queued and not overCap:
        from app.services.mesh import serve

        found = await serve.balances(conn, [r["requested_by"] for r in queued if r["requested_by"]])
        order = serve.fairnessOrder([r["requested_by"] or "" for r in queued], found)
        queued = sorted(queued, key=lambda r: (order.index(r["requested_by"] or ""), r["requested_at"]))
        for row in queued:
            if active >= limit or result["started"] >= STARTS_PER_PASS:
                break
            if _isResume(row):
                started = await _startResume(
                    conn, client, row, policy, settings, overrides, byHash.get(row["info_hash"])
                )
            elif scopeOf(settings) != "library":
                await _setState(
                    conn,
                    row["info_hash"],
                    "failed",
                    "Seed help only resumes torrents still in qBittorrent, so nothing is re-added from the library",
                )
                started = "failed"
            else:
                started = await _start(conn, client, row, policy, settings, overrides, present)
            if started in ("fetching", "seeding"):
                result["started"] += 1
                active += 1
            else:
                result["failed"] += 1
    return result


async def hasRows(conn: asyncpg.Connection) -> bool:
    """Whether a row still needs the pass, leaving out resumed torrents already handed back to the user."""
    return bool(
        await conn.fetchval(
            "SELECT 1 FROM mesh_seed_help WHERE state IN ('queued', 'fetching', 'checking', 'seeding', 'stopped', 'off') "
            "AND NOT (reason = $1 AND state = 'stopped') LIMIT 1",
            RESUME_REASON,
        )
    )


async def listView(conn: asyncpg.Connection) -> List[Dict[str, Any]]:
    """Every re-added torrent with its state, for the settings page."""
    rows = await conn.fetch("""
        SELECT s.info_hash, s.title, s.state, s.detail, s.reason, s.size, s.uploaded, s.requested_at, s.seeding_at,
               s.ended_at, s.save_path, m.name AS mesh_name,
               (SELECT mm.display_name FROM mesh_members mm WHERE mm.public_key = s.requested_by
                ORDER BY mm.mesh_id LIMIT 1) AS requested_by
        FROM mesh_seed_help s LEFT JOIN meshes m ON m.id = s.mesh_id
        ORDER BY s.updated_at DESC LIMIT 200
        """)
    return [_viewRow(dict(r)) for r in rows]


def _viewRow(row: Dict[str, Any]) -> Dict[str, Any]:
    """
    A seed help row with its state label. The detail is dropped when it repeats that label,
    since a row without a detail of its own stores the label as its detail.
    """
    label = STATE_LABELS.get(row["state"], row["state"])
    row["state_label"] = label
    if row.get("detail") == label:
        row["detail"] = None
    return row
