"""
Database reads and writes of media analysis.

media_analysis holds the per file state. A file needs analysis when it has no state row, when
its row is from an older ANALYSIS_VERSION, was marked stale because its season gained episodes,
or saw another file size. A failed analysis keeps its error and is tried again after
RETRY_SECONDS. The stored opening and closing fingerprints belong to the file size in
fingerprint_size and are read again when the file changes.
"""

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services import media_files
from app.services.media_analysis import fingerprints
from app.services.media_analysis.markers import Marker
from app.services.media_analysis.thumbnails import FOLDER, SheetLayout

ANALYSIS_VERSION = 1
RETRY_SECONDS = 24 * 3600
# Files shorter than this get no markers or thumbnails.
MIN_DURATION_SECONDS = 60.0
# A thumbnail request without an answer after this long is sent again.
THUMBNAIL_PENDING_SECONDS = 3 * 3600
ANALYZED_TYPES = ("movie", "show", "anime")

FILE_COLUMNS = (
    "mf.id, mf.media_type, mf.media_id, mf.file_path, mf.file_size, mf.duration_seconds, mf.streams, "
    "mf.chapters, mf.hdr_type, mf.dv_profile, mf.dv_bl_compat_id, mf.created_at"
)
_VIDEO_FILTER = f"""
    mf.media_type = ANY('{{{",".join(ANALYZED_TYPES)}}}'::text[])
    AND mf.probe_version >= {media_files.PROBE_VERSION}
    AND mf.streams @> '[{{"type": "video"}}]'::jsonb
    AND mf.duration_seconds >= {MIN_DURATION_SECONDS}
"""


@dataclass
class FileInfo:
    id: int
    path: str
    mediaType: str
    mediaId: int
    fileSize: Optional[int]
    duration: float
    streams: List[Dict[str, Any]]
    chapters: List[Dict[str, Any]]
    hdrType: Optional[str] = None
    episode: Optional[float] = None
    dvProfile: Optional[int] = None
    dvCompatId: Optional[int] = None

    @classmethod
    def fromRow(cls, row) -> "FileInfo":
        data = dict(row)
        streams = data.get("streams")
        chapters = data.get("chapters")
        return cls(
            id=data["id"],
            path=data["file_path"],
            mediaType=data["media_type"],
            mediaId=data["media_id"],
            fileSize=data.get("file_size"),
            duration=float(data.get("duration_seconds") or 0),
            streams=json.loads(streams) if isinstance(streams, str) else list(streams or []),
            chapters=json.loads(chapters) if isinstance(chapters, str) else list(chapters or []),
            hdrType=data.get("hdr_type"),
            episode=float(data["episode"]) if data.get("episode") is not None else None,
            dvProfile=data.get("dv_profile"),
            dvCompatId=data.get("dv_bl_compat_id"),
        )

    def mainVideo(self) -> Dict[str, Any]:
        return next((stream for stream in self.streams if stream.get("type") == "video"), {})


async def loadFile(db, fileId: int) -> Optional[FileInfo]:
    row = await db.fetchrow(f"SELECT {FILE_COLUMNS} FROM media_files mf WHERE mf.id = $1", fileId)
    return FileInfo.fromRow(row) if row else None


async def filesOfItem(db, mediaType: str, mediaId: int) -> List[FileInfo]:
    """The video files of a movie, show, anime, episode or anime episode."""
    if mediaType in ("movie", "show", "anime"):
        rows = await db.fetch(
            f"SELECT {FILE_COLUMNS} FROM media_files mf WHERE mf.media_type = $1 AND mf.media_id = $2 "
            f"AND {_VIDEO_FILTER} ORDER BY mf.file_path",
            mediaType,
            mediaId,
        )
    elif mediaType in ("episode", "anime_episode"):
        table = "episodes" if mediaType == "episode" else "anime_episodes"
        rows = await db.fetch(
            f"SELECT {FILE_COLUMNS} FROM media_files mf JOIN {table} e ON e.file_path = mf.file_path "
            f"WHERE e.id = $1 AND {_VIDEO_FILTER}",
            mediaId,
        )
    else:
        raise ValueError(f"Media analysis does not cover {mediaType}")
    return [FileInfo.fromRow(row) for row in rows]


EPISODE_TABLES = {"episode": "episodes", "anime_episode": "anime_episodes"}
# Probed files with a picture, whatever their length, for frames of episode cards.
_PICTURE_FILTER = f"""
    mf.probe_version >= {media_files.PROBE_VERSION}
    AND mf.streams @> '[{{"type": "video"}}]'::jsonb
"""


async def filesOfEpisodes(db, refs: Sequence[Tuple[str, int]]) -> Dict[Tuple[str, int], FileInfo]:
    """
    The probed video file of each episode and anime episode in refs, keyed by the ref, in one
    query per table. Episodes whose file is missing or not probed yet are left out.
    """
    found: Dict[Tuple[str, int], FileInfo] = {}
    for mediaType, table in EPISODE_TABLES.items():
        ids = sorted({int(mediaId) for refType, mediaId in refs if refType == mediaType})
        if not ids:
            continue
        rows = await db.fetch(
            f"SELECT e.id AS item_id, {FILE_COLUMNS} FROM media_files mf JOIN {table} e ON e.file_path = mf.file_path "
            f"WHERE e.id = ANY($1::int[]) AND {_PICTURE_FILTER}",
            ids,
        )
        for row in rows:
            found[(mediaType, row["item_id"])] = FileInfo.fromRow(row)
    return found


async def seasonFiles(db, info: FileInfo) -> List[FileInfo]:
    """
    Every analyzable file of the season a file belongs to, the file included, in episode order.
    A movie, or an episode file the episode tables do not list, is a season of its own.
    """
    if info.mediaType == "show":
        rows = await db.fetch(
            f"""
            WITH own AS (
                SELECT show_id, season_number FROM episodes WHERE file_path = $1 LIMIT 1
            )
            SELECT DISTINCT ON (mf.id) {FILE_COLUMNS}, e.episode_number AS episode
            FROM own
            JOIN episodes e ON e.show_id = own.show_id AND e.season_number = own.season_number
            JOIN media_files mf ON mf.file_path = e.file_path
            WHERE {_VIDEO_FILTER}
            ORDER BY mf.id, e.episode_number
            """,
            info.path,
        )
    elif info.mediaType == "anime":
        rows = await db.fetch(
            f"""
            WITH own AS (
                SELECT anime_id, season_number FROM anime_episodes WHERE file_path = $1 LIMIT 1
            )
            SELECT DISTINCT ON (mf.id) {FILE_COLUMNS}, e.episode_number AS episode
            FROM own
            JOIN anime_episodes e ON e.anime_id = own.anime_id
                AND e.season_number IS NOT DISTINCT FROM own.season_number
            JOIN media_files mf ON mf.file_path = e.file_path
            WHERE {_VIDEO_FILTER}
            ORDER BY mf.id, e.episode_number
            """,
            info.path,
        )
    else:
        rows = []
    files = [FileInfo.fromRow(row) for row in rows]
    if not any(member.id == info.id for member in files):
        files.append(info)
    files.sort(key=lambda member: (member.episode if member.episode is not None else float("inf"), member.id))
    return files


# State


async def analysisState(db, fileIds: Sequence[int]) -> Dict[int, Dict[str, Any]]:
    rows = await db.fetch("SELECT * FROM media_analysis WHERE media_file_id = ANY($1::int[])", list(fileIds))
    return {row["media_file_id"]: dict(row) for row in rows}


def storedFingerprints(state: Optional[Dict[str, Any]], info: FileInfo) -> Optional[Dict[str, Any]]:
    """The stored opening and closing fingerprints of a file while they match its size."""
    if not state or state.get("opening_fingerprint") is None or state.get("fingerprint_size") != info.fileSize:
        return None
    return {
        "opening": fingerprints.decodeItems(state["opening_fingerprint"]),
        "closing": fingerprints.decodeItems(state.get("closing_fingerprint")) or [],
        "closingStart": float(state.get("closing_start_seconds") or 0),
    }


async def saveFingerprints(db, info: FileInfo, opening: List[int], closing: List[int], closingStart: float) -> None:
    await db.execute(
        """
        INSERT INTO media_analysis (media_file_id, opening_fingerprint, closing_fingerprint, closing_start_seconds,
                                    fingerprint_size)
        VALUES ($1, $2, $3, $4, $5)
        ON CONFLICT (media_file_id) DO UPDATE SET
            opening_fingerprint = EXCLUDED.opening_fingerprint,
            closing_fingerprint = EXCLUDED.closing_fingerprint,
            closing_start_seconds = EXCLUDED.closing_start_seconds,
            fingerprint_size = EXCLUDED.fingerprint_size
        """,
        info.id,
        fingerprints.encodeItems(opening),
        fingerprints.encodeItems(closing),
        closingStart,
        info.fileSize,
    )


async def markAnalyzed(db, info: FileInfo, peerCount: int, error: Optional[str] = None) -> None:
    await db.execute(
        """
        INSERT INTO media_analysis (media_file_id, version, file_size, analyzed_at, error, peer_count, stale)
        VALUES ($1, $2, $3, NOW(), $4, $5, FALSE)
        ON CONFLICT (media_file_id) DO UPDATE SET
            version = EXCLUDED.version,
            file_size = EXCLUDED.file_size,
            analyzed_at = EXCLUDED.analyzed_at,
            error = EXCLUDED.error,
            peer_count = EXCLUDED.peer_count,
            stale = FALSE
        """,
        info.id,
        ANALYSIS_VERSION,
        info.fileSize,
        error[:1000] if error else None,
        peerCount,
    )


async def markStale(db, fileIds: Sequence[int]) -> None:
    if fileIds:
        await db.execute("UPDATE media_analysis SET stale = TRUE WHERE media_file_id = ANY($1::int[])", list(fileIds))


# Files whose markers are missing or out of date. $1 is ANALYSIS_VERSION and $2 RETRY_SECONDS.
_ANALYSIS_DUE = f"""
    FROM media_files mf
    LEFT JOIN media_analysis ma ON ma.media_file_id = mf.id
    WHERE {_VIDEO_FILTER}
      AND (ma.version IS NULL OR ma.version < $1 OR ma.stale
           OR ma.file_size IS DISTINCT FROM mf.file_size
           OR (ma.error IS NOT NULL AND ma.analyzed_at < NOW() - make_interval(secs => $2)))
"""

# Files without current thumbnails and without a pending request. $1 is THUMBNAIL_PENDING_SECONDS
# and $2 RETRY_SECONDS.
_THUMBNAILS_DUE = f"""
    FROM media_files mf
    LEFT JOIN media_thumbnails mt ON mt.media_file_id = mf.id
    LEFT JOIN media_analysis ma ON ma.media_file_id = mf.id
    WHERE {_VIDEO_FILTER}
      AND (mt.media_file_id IS NULL OR mt.file_size IS DISTINCT FROM mf.file_size)
      AND (ma.thumbnails_requested_at IS NULL
           OR ma.thumbnails_requested_at < NOW() - make_interval(secs => $1))
      AND (ma.thumbnails_failed_at IS NULL OR ma.thumbnails_failed_at < NOW() - make_interval(secs => $2))
"""


async def candidates(db, limit: int) -> List[FileInfo]:
    """Files that need analysis, newest import first."""
    rows = await db.fetch(
        f"""
        SELECT {FILE_COLUMNS}
        {_ANALYSIS_DUE}
        ORDER BY mf.created_at DESC, mf.id DESC
        LIMIT $3
        """,
        ANALYSIS_VERSION,
        float(RETRY_SECONDS),
        limit,
    )
    return [FileInfo.fromRow(row) for row in rows]


# Markers


async def markersFor(db, fileId: int) -> List[Dict[str, Any]]:
    rows = await db.fetch(
        "SELECT kind, start_seconds, end_seconds, confidence, source FROM media_markers "
        "WHERE media_file_id = $1 ORDER BY start_seconds",
        fileId,
    )
    return [
        {
            "kind": row["kind"],
            "start": row["start_seconds"],
            "end": row["end_seconds"],
            "confidence": row["confidence"],
            "source": row["source"],
        }
        for row in rows
    ]


async def openingEnds(db, fileIds: Sequence[int]) -> Dict[int, float]:
    """Where the intro or recap of each file ends, for the files that have either marker."""
    if not fileIds:
        return {}
    rows = await db.fetch(
        "SELECT media_file_id, max(end_seconds) AS opening_end FROM media_markers "
        "WHERE media_file_id = ANY($1::int[]) AND kind IN ('intro', 'recap') "
        "GROUP BY media_file_id",
        list(fileIds),
    )
    return {row["media_file_id"]: float(row["opening_end"]) for row in rows}


async def replaceMarkers(db, fileId: int, found: Sequence[Marker]) -> None:
    """
    Replace the markers analysis found for a file. Manual markers stay, and so do markers
    mesh members shared for kinds analysis did not find, see app.services.mesh.markers.
    """
    await db.execute("DELETE FROM media_markers WHERE media_file_id = $1 AND source NOT IN ('manual', 'mesh')", fileId)
    await db.execute(
        "DELETE FROM media_markers WHERE media_file_id = $1 AND source = 'mesh' AND kind = ANY($2::text[])",
        fileId,
        sorted({marker.kind for marker in found}),
    )
    if found:
        await db.executemany(
            "INSERT INTO media_markers (media_file_id, kind, start_seconds, end_seconds, confidence, source) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            [
                (fileId, marker.kind, max(0.0, marker.start), marker.end, marker.confidence, marker.source)
                for marker in found
            ],
        )


# Thumbnails


def folderPath(key: str) -> str:
    return f"{FOLDER}/{key}"


def keyOfPath(path: Optional[str]) -> Optional[str]:
    if not path or not path.startswith(FOLDER + "/"):
        return None
    return path[len(FOLDER) + 1 :]


async def thumbnailsFor(db, fileId: int) -> Optional[Dict[str, Any]]:
    row = await db.fetchrow("SELECT * FROM media_thumbnails WHERE media_file_id = $1", fileId)
    return dict(row) if row else None


async def thumbnailsOfFiles(db, fileIds: Sequence[int]) -> Dict[int, Dict[str, Any]]:
    """The thumbnail rows of several files keyed by file id, in one query."""
    if not fileIds:
        return {}
    rows = await db.fetch("SELECT * FROM media_thumbnails WHERE media_file_id = ANY($1::int[])", list(fileIds))
    return {row["media_file_id"]: dict(row) for row in rows}


async def saveThumbnails(
    db, fileId: int, layout: SheetLayout, sheetCount: int, key: str, fileSize: Optional[int]
) -> None:
    await db.execute(
        """
        INSERT INTO media_thumbnails (media_file_id, interval_seconds, columns, rows, tile_width, tile_height,
                                      sheet_count, path, file_size)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        ON CONFLICT (media_file_id) DO UPDATE SET
            interval_seconds = EXCLUDED.interval_seconds, columns = EXCLUDED.columns, rows = EXCLUDED.rows,
            tile_width = EXCLUDED.tile_width, tile_height = EXCLUDED.tile_height,
            sheet_count = EXCLUDED.sheet_count, path = EXCLUDED.path, file_size = EXCLUDED.file_size,
            created_at = NOW()
        """,
        fileId,
        float(layout.interval),
        layout.columns,
        layout.rows,
        layout.tileWidth,
        layout.tileHeight,
        sheetCount,
        folderPath(key),
        fileSize,
    )
    await db.execute(
        "UPDATE media_analysis SET thumbnails_requested_at = NULL, thumbnails_error = NULL, "
        "thumbnails_failed_at = NULL WHERE media_file_id = $1",
        fileId,
    )


async def markThumbnailsRequested(db, fileId: int) -> None:
    await db.execute(
        """
        INSERT INTO media_analysis (media_file_id, thumbnails_requested_at) VALUES ($1, NOW())
        ON CONFLICT (media_file_id) DO UPDATE SET thumbnails_requested_at = NOW()
        """,
        fileId,
    )


async def markThumbnailsFailed(db, fileId: int, error: str) -> None:
    await db.execute(
        """
        INSERT INTO media_analysis (media_file_id, thumbnails_error, thumbnails_failed_at) VALUES ($1, $2, NOW())
        ON CONFLICT (media_file_id) DO UPDATE SET
            thumbnails_error = EXCLUDED.thumbnails_error, thumbnails_failed_at = NOW(),
            thumbnails_requested_at = NULL
        """,
        fileId,
        error[:1000],
    )


async def thumbnailCandidates(db, limit: int) -> List[FileInfo]:
    """Files without current thumbnails and without a pending request, newest import first."""
    rows = await db.fetch(
        f"""
        SELECT {FILE_COLUMNS}
        {_THUMBNAILS_DUE}
        ORDER BY mf.created_at DESC, mf.id DESC
        LIMIT $3
        """,
        float(THUMBNAIL_PENDING_SECONDS),
        float(RETRY_SECONDS),
        limit,
    )
    return [FileInfo.fromRow(row) for row in rows]


async def thumbnailKeys(db) -> List[str]:
    rows = await db.fetch("SELECT path FROM media_thumbnails")
    return [key for key in (keyOfPath(row["path"]) for row in rows) if key]


async def backlog(db) -> Dict[str, Any]:
    """How many files wait for analysis and for thumbnails, how many are analyzed, and when the last one was."""
    analysisWaiting = await db.fetchval(f"SELECT count(*) {_ANALYSIS_DUE}", ANALYSIS_VERSION, float(RETRY_SECONDS))
    thumbnailsWaiting = await db.fetchval(
        f"SELECT count(*) {_THUMBNAILS_DUE}", float(THUMBNAIL_PENDING_SECONDS), float(RETRY_SECONDS)
    )
    analyzed = await db.fetchrow(
        "SELECT count(*) FILTER (WHERE error IS NULL) AS done, count(*) FILTER (WHERE error IS NOT NULL) AS failed, "
        "max(analyzed_at) AS last FROM media_analysis WHERE analyzed_at IS NOT NULL"
    )
    return {
        "analysisWaiting": int(analysisWaiting or 0),
        "thumbnailsWaiting": int(thumbnailsWaiting or 0),
        "analyzedFiles": int(analyzed["done"] or 0),
        "failedFiles": int(analyzed["failed"] or 0),
        "lastAnalyzedAt": analyzed["last"],
    }
