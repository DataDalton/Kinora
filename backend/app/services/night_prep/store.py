"""
Database rows of night prep, the copies in night_prep_copies and the bitrate factors in
content_bitrate_needs.

A copy row is ready once the stream service reported the copy written, failed when making it
failed, and skipped when the file needs no copy, so the pass looks at a file again only once
it changes. A row whose source no
longer has the size and modification time it was made from is stale and goes, with its file.
"""

from typing import Any, Dict, List, Optional

from app.services import media_files
from app.services.night_prep import plan

STATUS_READY = "ready"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"
VIDEO_TYPES = ("movie", "episode", "anime_episode")
# Copies used or made within this many days are not removed to make room for new ones.
PROTECT_DAYS = 7

_COPY_COLUMNS = """
    file_id, source_size, source_mtime_ns, audio_index, status, path, size_bytes, width, height,
    video_bitrate, audio_bitrate, audio_channels, duration_seconds, machine, error, seconds, created_at,
    last_used_at
"""


async def readyCopy(conn, fileId: int, fileSize: Optional[int]) -> Optional[Dict[str, Any]]:
    """The ready copy of a file made from its current size, or None."""
    row = await conn.fetchrow(
        f"SELECT {_COPY_COLUMNS} FROM night_prep_copies WHERE file_id = $1 AND status = $2",
        fileId,
        STATUS_READY,
    )
    if row is None or (fileSize is not None and row["source_size"] != fileSize):
        return None
    return dict(row)


async def markUsed(conn, fileId: int) -> None:
    await conn.execute(
        "UPDATE night_prep_copies SET last_used_at = (now() AT TIME ZONE 'UTC') WHERE file_id = $1", fileId
    )


async def saveSkipped(conn, row: Dict[str, Any]) -> None:
    await conn.execute(
        """
        INSERT INTO night_prep_copies (file_id, source_size, source_mtime_ns, status)
        VALUES ($1, $2, 0, $3) ON CONFLICT (file_id) DO NOTHING
        """,
        row["id"],
        int(row.get("file_size") or 0),
        STATUS_SKIPPED,
    )


async def saveOutcome(conn, request: Dict[str, Any], outcome: Dict[str, Any]) -> None:
    ready = outcome.get("status") == "done"
    await conn.execute(
        """
        INSERT INTO night_prep_copies (
            file_id, source_size, source_mtime_ns, audio_index, status, path, size_bytes, width, height,
            video_bitrate, audio_bitrate, audio_channels, duration_seconds, machine, error, seconds
        ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16)
        ON CONFLICT (file_id) DO UPDATE SET source_size = EXCLUDED.source_size,
            source_mtime_ns = EXCLUDED.source_mtime_ns, audio_index = EXCLUDED.audio_index,
            status = EXCLUDED.status, path = EXCLUDED.path, size_bytes = EXCLUDED.size_bytes,
            width = EXCLUDED.width, height = EXCLUDED.height, video_bitrate = EXCLUDED.video_bitrate,
            audio_bitrate = EXCLUDED.audio_bitrate, audio_channels = EXCLUDED.audio_channels,
            duration_seconds = EXCLUDED.duration_seconds, machine = EXCLUDED.machine, error = EXCLUDED.error,
            seconds = EXCLUDED.seconds, created_at = (now() AT TIME ZONE 'UTC'), last_used_at = NULL
        """,
        request["fileId"],
        int(request.get("size") or 0),
        int(request.get("mtimeNs") or 0),
        request.get("audioIndex"),
        STATUS_READY if ready else STATUS_FAILED,
        outcome.get("path") if ready else None,
        outcome.get("sizeBytes") if ready else None,
        request.get("width"),
        request.get("height"),
        request.get("targetBitrate"),
        request.get("audioBitrate"),
        2 if request.get("audioIndex") is not None else None,
        request.get("duration"),
        outcome.get("machine"),
        None if ready else str(outcome.get("error") or "")[:500],
        outcome.get("seconds"),
    )


async def usedBytes(conn) -> int:
    return int(
        await conn.fetchval(
            "SELECT COALESCE(SUM(size_bytes), 0) FROM night_prep_copies WHERE status = $1", STATUS_READY
        )
    )


async def listCopies(conn, limit: int = 200) -> List[Dict[str, Any]]:
    rows = await conn.fetch(
        f"""
        SELECT {", ".join("c." + column.strip() for column in _COPY_COLUMNS.split(","))},
            f.file_path AS source_path, f.file_size AS current_size
        FROM night_prep_copies c JOIN media_files f ON f.id = c.file_id
        ORDER BY c.created_at DESC LIMIT $1
        """,
        limit,
    )
    return [dict(row) for row in rows]


async def staleCopies(conn) -> List[Dict[str, Any]]:
    """Copies whose source changed size since they were made."""
    rows = await conn.fetch("""
        SELECT c.file_id, c.path FROM night_prep_copies c JOIN media_files f ON f.id = c.file_id
        WHERE f.file_size IS DISTINCT FROM c.source_size
        """)
    return [dict(row) for row in rows]


async def evictable(conn) -> List[Dict[str, Any]]:
    """Ready copies that may go to make room, least recently used first."""
    rows = await conn.fetch(
        """
        SELECT file_id, path, size_bytes FROM night_prep_copies
        WHERE status = $1 AND COALESCE(last_used_at, created_at) < (now() AT TIME ZONE 'UTC') - make_interval(days => $2)
        ORDER BY COALESCE(last_used_at, created_at)
        """,
        STATUS_READY,
        PROTECT_DAYS,
    )
    return [dict(row) for row in rows]


async def evictionOrder(conn) -> List[Dict[str, Any]]:
    """Every ready copy in the order a lowered cap removes them.

    The copies evictable answers come first in its order, then the copies used or made within
    PROTECT_DAYS, least recently used first, since a cap set below what those take still holds.
    """
    rows = await conn.fetch(
        """
        SELECT file_id, path, size_bytes FROM night_prep_copies WHERE status = $1
        ORDER BY COALESCE(last_used_at, created_at) >= (now() AT TIME ZONE 'UTC') - make_interval(days => $2),
            COALESCE(last_used_at, created_at)
        """,
        STATUS_READY,
        PROTECT_DAYS,
    )
    return [dict(row) for row in rows]


async def readyPaths(conn) -> List[Dict[str, Any]]:
    rows = await conn.fetch("SELECT file_id, path FROM night_prep_copies WHERE status = $1", STATUS_READY)
    return [dict(row) for row in rows]


async def deleteCopies(conn, fileIds: List[int]) -> None:
    if fileIds:
        await conn.execute("DELETE FROM night_prep_copies WHERE file_id = ANY($1::int[])", fileIds)


async def candidates(conn, limit: int) -> List[Dict[str, Any]]:
    """Probed video files without a copy row and large enough for one, newest imports first."""
    rows = await conn.fetch(
        f"""
        SELECT {media_files.ROW_COLUMNS} FROM media_files f
        WHERE f.media_type = ANY($1::text[]) AND f.probe_version >= $2 AND f.file_size >= $3
            AND f.duration_seconds > 0
            AND NOT EXISTS (SELECT 1 FROM night_prep_copies c WHERE c.file_id = f.id)
        ORDER BY f.created_at DESC, f.id DESC LIMIT $4
        """,
        list(VIDEO_TYPES),
        media_files.PROBE_VERSION,
        plan.MIN_SOURCE_BYTES,
        limit,
    )
    return [media_files._decodeRow(row) for row in rows]


# Bitrate factors


async def factorFor(conn, fileId: int, fileSize: Optional[int]) -> Optional[float]:
    row = await conn.fetchrow("SELECT factor, source_size FROM content_bitrate_needs WHERE file_id = $1", fileId)
    if row is None or (fileSize is not None and row["source_size"] != fileSize):
        return None
    return float(row["factor"])


async def saveFactor(conn, fileId: int, fileSize: int, factor: float, bitrate: int) -> None:
    await conn.execute(
        """
        INSERT INTO content_bitrate_needs (file_id, source_size, factor, measured_bitrate)
        VALUES ($1, $2, $3, $4)
        ON CONFLICT (file_id) DO UPDATE SET source_size = EXCLUDED.source_size, factor = EXCLUDED.factor,
            measured_bitrate = EXCLUDED.measured_bitrate, measured_at = (now() AT TIME ZONE 'UTC')
        """,
        fileId,
        fileSize,
        factor,
        bitrate,
    )


async def unmeasured(conn, limit: int) -> List[Dict[str, Any]]:
    """Probed video files with no current measurement, newest imports first."""
    rows = await conn.fetch(
        f"""
        SELECT {media_files.ROW_COLUMNS} FROM media_files f
        WHERE f.media_type = ANY($1::text[]) AND f.probe_version >= $2 AND f.duration_seconds > 0
            AND NOT EXISTS (
                SELECT 1 FROM content_bitrate_needs n WHERE n.file_id = f.id AND n.source_size = f.file_size
            )
        ORDER BY f.created_at DESC, f.id DESC LIMIT $3
        """,
        list(VIDEO_TYPES),
        media_files.PROBE_VERSION,
        limit,
    )
    return [media_files._decodeRow(row) for row in rows]


async def summary(conn) -> Dict[str, Any]:
    row = await conn.fetchrow("""
        SELECT COUNT(*) FILTER (WHERE status = 'ready') AS ready,
            COUNT(*) FILTER (WHERE status = 'failed') AS failed,
            COALESCE(SUM(size_bytes) FILTER (WHERE status = 'ready'), 0) AS used_bytes,
            COUNT(*) FILTER (WHERE status = 'ready' AND last_used_at IS NOT NULL) AS played
        FROM night_prep_copies
        """)
    measured = await conn.fetchval("SELECT COUNT(*) FROM content_bitrate_needs")
    return {
        "ready": row["ready"],
        "failed": row["failed"],
        "usedBytes": int(row["used_bytes"]),
        "played": row["played"],
        "measured": measured,
    }
