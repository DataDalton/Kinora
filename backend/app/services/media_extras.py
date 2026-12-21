"""
The extras index, the featurettes, trailers, deleted scenes and other bonus videos of movies,
shows and anime, see app.services.extras_detection for what counts as one.

indexOwner reads one item's folder and brings its media_extras rows in line with disk. Rows are
added for new files, updated when a file's kind, title, season or size changed, and removed when
the file is gone. Imports and rescans call it for their item, and the backfill job reads every
item with a file once, after app.services.extras_sources linked what its download folder holds. Probing is lazy. playableFiles probes an extra at its
first play and the row's duration is copied from the probe at the next index or detail read.

A show or anime extra is also matched against the series' episodes by title. One whose title,
without a part marker, is a season 0 episode's title is that special's file, such as
"Featurettes/Spark of Rebellion - Part 1.mkv". Its row keeps special_episode_id and part_number,
the special records the lowest part as its file when it had none, and the extra is left out of
every extras list. The special plays its parts as one item, see app.services.episode_parts. Any
other extra whose title holds an episode's title, such as "Inside Droids in Distress", keeps
that episode in episode_id, and the episode's row lists it.

An extra plays as media type extra with the extra's id. Its library, permissions and the
profile's content filter are those of its owner, so a show's extra needs shows.play and a kids
profile sees the extras of the titles it may see. Resume positions live in extra_progress per
profile. Extras never write watch_progress, so they never count toward watched state, Continue
watching, Next up, home rows, stats or Year in review.
"""

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from app.services import extras_detection, library_paths
from app.services.folder_selector import resolve_media_folder
from app.db.connection import oneConnection

logger = logging.getLogger(__name__)

MEDIA_TYPE = "extra"
INDEX_TASK = "app.tasks.media_extras.index_item_extras"

# Owner type of an extra, mapped to its item table and the playable media type whose library
# and permissions it follows.
OWNERS: Dict[str, Tuple[str, str]] = {
    "movie": ("movies", "movie"),
    "show": ("shows", "episode"),
    "anime": ("anime", "anime_episode"),
}
_EPISODE_TABLES = {"show": ("episodes", "show_id"), "anime": ("anime_episodes", "anime_id")}

# Positions below this many seconds start an extra from the beginning, the share of the duration
# past which it starts over, matching the rules of watch progress.
MIN_RESUME_SECONDS = 30.0
FINISHED_FRACTION = 0.9

_ROW_COLUMNS = (
    "x.id, x.owner_type, x.owner_id, x.season_number, x.kind, x.title, x.file_path, x.file_size, "
    "COALESCE(x.duration_seconds, mf.duration_seconds) AS duration_seconds, x.sort_order, mf.id AS file_id, "
    "x.group_name, x.episode_id, x.special_episode_id, x.part_number"
)


def playTypeOf(ownerType: str) -> str:
    """The playable media type whose library and permissions an owner's extras follow."""
    return OWNERS[ownerType][1]


def sortKey(row: Dict[str, Any]) -> Tuple:
    """Order of extras, by kind, then the files directly in the extras folder before each group, then sort order and title."""
    order = row.get("sort_order")
    group = row.get("group_name")
    return (
        extras_detection.kindRank(row["kind"]),
        group is not None,
        (group or "").lower(),
        order is None,
        order or 0,
        (row["title"] or "").lower(),
        row["id"],
    )


# Folders


def _seriesFolderOf(path: str) -> str:
    """The series folder of an episode file, one level above a season folder."""
    parent = os.path.dirname(path)
    if extras_detection.seasonOfFolder(os.path.basename(parent)) is not None:
        return os.path.dirname(parent)
    return parent


def _insideExtrasFolder(path: str) -> bool:
    return any(extras_detection.folderKind(part) is not None for part in os.path.normpath(path).split(os.sep)[:-1])


async def ownerFolder(conn, ownerType: str, ownerId: int) -> Tuple[Optional[str], List[str]]:
    """
    The folder an item's extras are read from and its recorded main files. None when the item has
    no file, or when its folder would be a root folder, where a loose movie file shares the folder
    with other titles.
    """
    if ownerType == "movie":
        row = await conn.fetchrow("SELECT file_path FROM movies WHERE id = $1", ownerId)
        filePath = row["file_path"] if row else None
        if not filePath:
            return None, []
        isDir = await asyncio.to_thread(os.path.isdir, filePath)
        folder = filePath if isDir else os.path.dirname(filePath)
        mainFiles = [] if isDir else [filePath]
        versions = await conn.fetch(
            "SELECT file_path FROM media_files WHERE media_type = 'movie' AND media_id = $1", ownerId
        )
        mainFiles += [version["file_path"] for version in versions]
    else:
        table, parentColumn = _EPISODE_TABLES[ownerType]
        itemTable = OWNERS[ownerType][0]
        rootFolderId = await conn.fetchval(f"SELECT root_folder_id FROM {itemTable} WHERE id = $1", ownerId)
        rows = await conn.fetch(
            f"SELECT file_path FROM {table} WHERE {parentColumn} = $1 AND file_path IS NOT NULL ORDER BY id",
            ownerId,
        )
        mainFiles = [row["file_path"] for row in rows]
        if not mainFiles:
            return None, []
        # A special held by an extra records a file inside an extras folder, which never names the series folder.
        anchor = next((path for path in mainFiles if not _insideExtrasFolder(path)), mainFiles[0])
        folder = await resolve_media_folder(conn, rootFolderId, anchor)
        if folder and os.path.normpath(folder) == os.path.normpath(os.path.dirname(anchor)):
            folder = _seriesFolderOf(anchor)
    if not folder:
        return None, mainFiles
    roots = await library_paths.configuredRoots(conn)
    if library_paths.resolvePath(folder) in roots:
        return None, mainFiles
    return folder, mainFiles


# Indexing


async def indexOwner(db, ownerType: str, ownerId: int) -> Dict[str, int]:
    """
    Bring one item's extras rows in line with its folder and record the scan. Returns how many
    rows were added, updated and removed. An item without a folder keeps no extras. db is a
    connection or the pool. With the pool no connection is held while the folder is read, and the
    writes take one connection for their transaction.
    """
    if ownerType not in OWNERS:
        raise ValueError(f"Extras belong to movies, shows and anime, not {ownerType}")
    folder, mainFiles = await ownerFolder(db, ownerType, ownerId)
    found = await asyncio.to_thread(_readFolder, folder, mainFiles, ownerType != "movie") if folder else []
    episodes = await _seriesEpisodes(db, ownerType, ownerId)
    links = _episodeLinks(found, episodes)
    stored = await db.fetch(
        "SELECT id, file_path, kind, title, season_number, sort_order, file_size, duration_seconds, group_name, "
        "episode_id, special_episode_id, part_number FROM media_extras WHERE owner_type = $1 AND owner_id = $2",
        ownerType,
        ownerId,
    )
    byPath = {row["file_path"]: row for row in stored}
    foundPaths = {entry[0] for entry in found}
    counts = {"added": 0, "updated": 0, "removed": 0}
    async with oneConnection(db) as conn, conn.transaction():
        gone = [row for row in stored if row["file_path"] not in foundPaths]
        if gone:
            await conn.execute("DELETE FROM media_extras WHERE id = ANY($1::int[])", [row["id"] for row in gone])
            counts["removed"] = len(gone)
            await _forgetSpecialFiles(conn, ownerType, ownerId, gone)
        for path, kind, season, title, sortOrder, size, group in found:
            episodeId, specialId, part = links.get(path, (None, None, None))
            values = (kind, title, season, sortOrder, size, group, episodeId, specialId, part)
            existing = byPath.get(path)
            if (
                existing is not None
                and (
                    existing["kind"],
                    existing["title"],
                    existing["season_number"],
                    existing["sort_order"],
                    existing["file_size"],
                    existing["group_name"],
                    existing["episode_id"],
                    existing["special_episode_id"],
                    existing["part_number"],
                )
                == values
            ):
                continue
            # A file another item listed before, after a move between folders, changes owner here.
            await conn.execute(
                """
                INSERT INTO media_extras (owner_type, owner_id, season_number, kind, title, file_path, file_size,
                                          sort_order, group_name, episode_id, special_episode_id, part_number,
                                          duration_seconds)
                VALUES ($1, $2, $3, $4, $5, $6::text, $7, $8, $9, $10, $11, $12,
                        (SELECT duration_seconds FROM media_files WHERE file_path = $6::text))
                ON CONFLICT (file_path) DO UPDATE SET
                    owner_type = EXCLUDED.owner_type, owner_id = EXCLUDED.owner_id,
                    season_number = EXCLUDED.season_number, kind = EXCLUDED.kind, title = EXCLUDED.title,
                    file_size = EXCLUDED.file_size, sort_order = EXCLUDED.sort_order,
                    group_name = EXCLUDED.group_name, episode_id = EXCLUDED.episode_id,
                    special_episode_id = EXCLUDED.special_episode_id, part_number = EXCLUDED.part_number,
                    duration_seconds = COALESCE(EXCLUDED.duration_seconds, media_extras.duration_seconds),
                    updated_at = NOW()
                """,
                ownerType,
                ownerId,
                season,
                kind,
                title,
                path,
                size,
                sortOrder,
                group,
                episodeId,
                specialId,
                part,
            )
            counts["updated" if existing is not None else "added"] += 1
        await _recordSpecialFiles(conn, ownerType, ownerId, found, links)
        await conn.execute(
            "UPDATE media_extras x SET duration_seconds = mf.duration_seconds, updated_at = NOW() "
            "FROM media_files mf WHERE x.owner_type = $1 AND x.owner_id = $2 AND x.duration_seconds IS NULL "
            "AND mf.file_path = x.file_path AND mf.duration_seconds IS NOT NULL",
            ownerType,
            ownerId,
        )
        await conn.execute(
            "INSERT INTO media_extra_scans (owner_type, owner_id, scanned_at) VALUES ($1, $2, NOW()) "
            "ON CONFLICT (owner_type, owner_id) DO UPDATE SET scanned_at = NOW()",
            ownerType,
            ownerId,
        )
    return counts


def _readFolder(folder: str, mainFiles: List[str], series: bool) -> List[Tuple]:
    """The extras of a folder with each file's size, from one walk."""
    result = []
    for path, kind, season, title, sortOrder, group in extras_detection.findExtras(folder, mainFiles, series):
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        result.append((path, kind, season, title[:500], sortOrder, size, group[:255] if group else None))
    return result


# Episode links


async def _seriesEpisodes(conn, ownerType: str, ownerId: int) -> List[Dict[str, Any]]:
    """The id, season, title and file of every episode of a show or anime, none for a movie."""
    if ownerType not in _EPISODE_TABLES:
        return []
    table, parentColumn = _EPISODE_TABLES[ownerType]
    rows = await conn.fetch(
        f"SELECT id, season_number, title, file_path FROM {table} WHERE {parentColumn} = $1 ORDER BY id", ownerId
    )
    return [dict(row) for row in rows]


def _episodeLinks(found: List[Tuple], episodes: List[Dict[str, Any]]) -> Dict[str, Tuple]:
    """
    The (episode id, special id, part number) of each found extra by path. An extra whose title
    is a season 0 episode's title holds that special, unless the special already records a file
    of its own outside the extras folders. Such an extra stays a listed extra, linked to the special as the
    episode it is about. Any other extra links to the episode whose title its own holds, looked
    for in the extra's season when it sits in a season folder.
    """
    if not episodes:
        return {}
    specials = [(row["id"], row["title"]) for row in episodes if row["season_number"] == 0 and row["title"]]
    fileOf = {row["id"]: row["file_path"] for row in episodes}
    matched = {}
    for path, _kind, _season, title, *_rest in found:
        special = extras_detection.matchSpecial(title, specials) if specials else None
        if special is not None:
            matched[path] = special
    heldBy: Dict[int, set] = {}
    for path, (specialId, _part) in matched.items():
        heldBy.setdefault(specialId, set()).add(path)
    links = {}
    for path, _kind, season, title, *_rest in found:
        if path in matched:
            specialId, part = matched[path]
            ownFile = fileOf.get(specialId)
            # A recorded file inside an extras folder was held by an extra, possibly one now gone.
            if ownFile and ownFile not in heldBy[specialId] and not _insideExtrasFolder(ownFile):
                links[path] = (specialId, None, None)
            else:
                links[path] = (None, specialId, part)
            continue
        candidates = [
            (row["id"], row["title"])
            for row in episodes
            if row["title"] and (season is None or row["season_number"] == season)
        ]
        episodeId = extras_detection.matchEpisode(title, candidates)
        if episodeId is not None:
            links[path] = (episodeId, None, None)
    return links


async def _recordSpecialFiles(conn, ownerType: str, ownerId: int, found: List[Tuple], links: Dict[str, Tuple]) -> None:
    """
    Record the lowest part of each special held by extras as that special's file, when the
    special has no file or already records one of those parts. A special with a file of its
    own keeps it.
    """
    bySpecial: Dict[int, List[Tuple[int, str, int]]] = {}
    for path, _kind, _season, _title, _order, size, _group in found:
        _episodeId, specialId, part = links.get(path, (None, None, None))
        if specialId is not None:
            bySpecial.setdefault(specialId, []).append((part or 0, path, size))
    if not bySpecial:
        return
    table, _parentColumn = _EPISODE_TABLES[ownerType]
    for specialId, parts in bySpecial.items():
        parts.sort()
        _part, path, size = parts[0]
        await conn.execute(
            f"UPDATE {table} SET has_file = TRUE, file_path = $2, file_size = $3, updated_at = NOW() "
            "WHERE id = $1 AND (file_path IS NULL OR file_path = ANY($4::text[])) "
            "AND file_path IS DISTINCT FROM $2",
            specialId,
            path,
            size,
            [entry[1] for entry in parts],
        )
    if ownerType == "anime":
        await conn.execute("UPDATE anime SET has_file = TRUE, updated_at = NOW() WHERE id = $1", ownerId)


async def _forgetSpecialFiles(conn, ownerType: str, ownerId: int, gone: List[Any]) -> None:
    """Clear the file of a special that recorded an extra whose file is gone. A part still on disk takes its place in the same index."""
    from app.services import episode_files

    for row in gone:
        if row["special_episode_id"] is None:
            continue
        table, _parentColumn = _EPISODE_TABLES[ownerType]
        cleared = await conn.fetchval(
            f"SELECT id FROM {table} WHERE id = $1 AND file_path = $2", row["special_episode_id"], row["file_path"]
        )
        if cleared is not None:
            await episode_files.clearEpisodeFile(conn, ownerType, ownerId, cleared)


def queueIndex(ownerType: Optional[str], ownerId: Optional[int]) -> None:
    """Queue the extras index of one item. A queueing failure is logged and left to the next rescan."""
    if ownerType not in OWNERS or ownerId is None:
        return
    try:
        from app.tasks.media_extras import index_item_extras

        index_item_extras.apply_async(args=[ownerType, int(ownerId)], countdown=5)
    except Exception as e:
        logger.warning(f"Could not queue the extras index of {ownerType} {ownerId}. {e}")


async def indexQuietly(conn, ownerType: str, ownerId: int) -> None:
    """indexOwner for routes that must not fail because of it. Errors are logged."""
    try:
        await indexOwner(conn, ownerType, ownerId)
    except Exception as e:
        logger.warning(f"Could not index the extras of {ownerType} {ownerId}. {e}")


# Reads


async def rowsOf(conn, ownerType: str, ownerId: int) -> List[Dict[str, Any]]:
    """Every listed extra of an item in display order, the files of specials left out."""
    rows = await conn.fetch(
        f"SELECT {_ROW_COLUMNS} FROM media_extras x LEFT JOIN media_files mf ON mf.file_path = x.file_path "
        "WHERE x.owner_type = $1 AND x.owner_id = $2 AND x.special_episode_id IS NULL",
        ownerType,
        ownerId,
    )
    return sorted((dict(row) for row in rows), key=sortKey)


async def rowOf(conn, extraId: int) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(
        f"SELECT {_ROW_COLUMNS} FROM media_extras x LEFT JOIN media_files mf ON mf.file_path = x.file_path "
        "WHERE x.id = $1",
        extraId,
    )
    return dict(row) if row else None


def describe(row: Dict[str, Any], thumbnailUrl: Optional[str] = None) -> Dict[str, Any]:
    """One extra as the Watch detail lists it."""
    duration = row.get("duration_seconds")
    return {
        "id": row["id"],
        "kind": row["kind"],
        "title": row["title"],
        "seasonNumber": row["season_number"],
        "group": row.get("group_name"),
        "episodeId": row.get("episode_id"),
        "durationSeconds": round(duration) if duration else None,
        "thumbnailUrl": thumbnailUrl,
    }


async def thumbnailLinks(conn, userId: int, rows: List[Dict[str, Any]]) -> Dict[int, str]:
    """
    Frame links of the extras whose file was probed, by extra id, from the frame service. Extras
    not probed yet get none, and their cards show the item's backdrop. Nothing is linked when the
    cache server can't be reached.
    """
    from app.core.cache import getCacheClient
    from app.services.media_analysis import store, thumbnails
    from app.services.playback import frame_links, frames

    probed = [row for row in rows if row.get("file_id") and row.get("duration_seconds")]
    if not probed:
        return {}
    client = await getCacheClient()
    if client is None:
        return {}
    infos = {}
    for row in probed:
        info = await store.loadFile(conn, row["file_id"])
        if info is not None and info.mainVideo():
            infos[row["id"]] = info
    if not infos:
        return {}
    keys = await asyncio.to_thread(
        lambda: {extraId: thumbnails.keyForPath(info.id, info.path) for extraId, info in infos.items()}
    )
    stored = await store.thumbnailsOfFiles(conn, [info.id for info in infos.values()])
    sources = {}
    for extraId, info in infos.items():
        key = keys.get(extraId)
        source = frame_links.sourceOf(info, key, stored.get(info.id)) if key else None
        if source is not None:
            sources[extraId] = source
    try:
        await frames.saveSources(client, list(sources.values()))
    except Exception as error:
        logger.warning("Extras frame sources were not stored: %s", error)
        return {}
    links = {}
    for extraId, source in sources.items():
        info = infos[extraId]
        second = frames.clampSecond(info.duration * frame_links.COVER_SHARE, info.duration)
        links[extraId] = frames.frameLink(info.id, second, source["version"], frames.frameToken(userId, info.id))
    return links


async def detailExtras(conn, userId: int, ownerType: str, ownerId: int) -> Dict[Optional[int], List[Dict[str, Any]]]:
    """The described extras of an item grouped by season number, None for the item's own, in display order."""
    rows = await rowsOf(conn, ownerType, ownerId)
    if not rows:
        return {}
    links = await thumbnailLinks(conn, userId, rows)
    grouped: Dict[Optional[int], List[Dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(row["season_number"], []).append(describe(row, links.get(row["id"])))
    return grouped


def localTrailerId(extras: List[Dict[str, Any]]) -> Optional[int]:
    """The first trailer among an item's own extras, which the Trailer button plays before an online one."""
    return next((extra["id"] for extra in extras if extra["kind"] == extras_detection.TRAILER), None)


# Playback


async def ownerOf(conn, extraId: int) -> Optional[Tuple[str, int]]:
    row = await conn.fetchrow("SELECT owner_type, owner_id FROM media_extras WHERE id = $1", extraId)
    return (row["owner_type"], row["owner_id"]) if row else None


async def ownerVisible(conn, profile, ownerType: str, ownerId: int) -> bool:
    """True when the owner exists and the profile's content filter lets it through."""
    from app.services import profiles

    table = OWNERS[ownerType][0]
    condition, params = await profiles.profileContentFilter(conn, profile, ownerType, "item", paramStart=2)
    return bool(
        await conn.fetchval(
            f"SELECT EXISTS(SELECT 1 FROM {table} item WHERE item.id = $1 AND {condition})", ownerId, *params
        )
    )


async def accessProblem(conn, permissions, profile, extraId: int) -> Optional[Tuple[int, str]]:
    """
    The status and message that refuse playing an extra, or None when the viewer may play it. The
    owner's play permission and the profile's content filter on the owner decide.
    """
    owner = await ownerOf(conn, extraId)
    if owner is None:
        return 404, "This item is not available on this profile."
    ownerType, ownerId = owner
    scope = {"movie": "movies", "show": "shows", "anime": "anime"}[ownerType]
    if f"{scope}.play" not in set(permissions or []):
        names = {"movies": "movies", "shows": "TV shows", "anime": "anime"}
        return 403, f"Your account is not allowed to play {names[scope]}."
    if not await ownerVisible(conn, profile, ownerType, ownerId):
        return 404, "This item is not available on this profile."
    return None


async def itemDetails(conn, extraIds: List[int]) -> Dict[int, Dict[str, Any]]:
    """Title, artwork and owner of each extra, for the player and the next item card."""
    if not extraIds:
        return {}
    rows = await conn.fetch(
        """
        SELECT x.id, x.title, x.season_number, x.owner_type, x.owner_id,
               COALESCE(m.title, s.title, a.title) AS owner_title,
               COALESCE(m.poster_path, s.poster_path, a.poster_path) AS poster_path,
               COALESCE(m.backdrop_path, s.backdrop_path, a.backdrop_path) AS backdrop_path
        FROM media_extras x
        LEFT JOIN movies m ON x.owner_type = 'movie' AND m.id = x.owner_id
        LEFT JOIN shows s ON x.owner_type = 'show' AND s.id = x.owner_id
        LEFT JOIN anime a ON x.owner_type = 'anime' AND a.id = x.owner_id
        WHERE x.id = ANY($1::int[])
        """,
        extraIds,
    )
    details = {}
    for row in rows:
        ownerName = row["owner_title"] or ""
        if row["season_number"] is not None:
            season = "Specials" if row["season_number"] == 0 else f"Season {row['season_number']}"
            ownerName = f"{ownerName}, {season}" if ownerName else season
        details[row["id"]] = {
            "title": row["title"],
            "posterPath": row["poster_path"],
            "backdropPath": row["backdrop_path"],
            "stillPath": None,
            "show": None,
            "album": None,
            "owner": {"type": row["owner_type"], "id": row["owner_id"], "title": row["owner_title"]},
            "ownerName": ownerName or None,
        }
    return details


async def nextExtra(conn, extraId: int) -> Optional[Dict[str, Any]]:
    """The extra that plays after this one, the next of the same item in display order."""
    owner = await ownerOf(conn, extraId)
    if owner is None:
        return None
    rows = await rowsOf(conn, *owner)
    position = next((index for index, row in enumerate(rows) if row["id"] == extraId), None)
    if position is None or position + 1 >= len(rows):
        return None
    following = rows[position + 1]
    return {"mediaType": MEDIA_TYPE, "mediaId": following["id"], "title": following["title"]}


async def specialParts(conn, mediaType: str, episodeId: int) -> Dict[str, int]:
    """
    The part number of each file of a special held by extras in parts, by path, in part order.
    Empty for an episode no extras hold in parts. The special plays them as one item, see
    app.services.episode_parts.
    """
    ownerType = {"episode": "show", "anime_episode": "anime"}.get(mediaType)
    if ownerType is None:
        return {}
    rows = await conn.fetch(
        "SELECT file_path, part_number FROM media_extras WHERE owner_type = $1 AND special_episode_id = $2 "
        "AND part_number IS NOT NULL ORDER BY part_number, id",
        ownerType,
        episodeId,
    )
    return {row["file_path"]: row["part_number"] for row in rows}


# Progress


def resumeFrom(position: Optional[float], duration: Optional[float]) -> float:
    """Where an extra continues, the start for a position near the start or the end."""
    if position is None or position < MIN_RESUME_SECONDS:
        return 0.0
    if duration and position >= duration * FINISHED_FRACTION:
        return 0.0
    return float(position)


async def recordProgress(profileId: int, extraId: int, position: float, duration: Optional[float]) -> None:
    """Save the position of an extra for a profile. An extra that is gone is ignored."""
    from app.db import get_pool

    if duration is not None and duration <= 0:
        duration = None
    position = max(0.0, float(position))
    if duration:
        position = min(position, float(duration))
    pool = await get_pool()
    await pool.execute(
        """
        INSERT INTO extra_progress (profile_id, extra_id, position_seconds, duration_seconds, updated_at)
        SELECT $1, x.id, $3, $4, NOW() FROM media_extras x
        WHERE x.id = $2 AND EXISTS (SELECT 1 FROM viewer_profiles vp WHERE vp.id = $1)
        ON CONFLICT (profile_id, extra_id) DO UPDATE SET
            position_seconds = EXCLUDED.position_seconds,
            duration_seconds = COALESCE(EXCLUDED.duration_seconds, extra_progress.duration_seconds),
            updated_at = NOW()
        """,
        profileId,
        extraId,
        position,
        duration,
    )
    if duration:
        await pool.execute(
            "UPDATE media_extras SET duration_seconds = $2 WHERE id = $1 AND duration_seconds IS NULL",
            extraId,
            duration,
        )


async def resumePosition(conn, profileId: int, extraId: int) -> float:
    row = await conn.fetchrow(
        "SELECT position_seconds, duration_seconds FROM extra_progress WHERE profile_id = $1 AND extra_id = $2",
        profileId,
        extraId,
    )
    return resumeFrom(row["position_seconds"], row["duration_seconds"]) if row else 0.0
