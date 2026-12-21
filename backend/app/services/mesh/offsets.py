"""
Subtitle delays shared between the members of an invite mesh.

When a profile sets the delay of a subtitle track, this instance publishes one subtitle.offset
record per mesh with the delay in milliseconds, when the share switch is on and the import
recorded which torrent the video came from. A record names the video by the torrent's info
hash and the file's size, and the track as s:<stream index> for an embedded track or as
d:<SHA-256 of the file> for a subtitle file beside the video, so it never carries a file name,
the subtitle text or who watched. Only releases privacy.outgoingRelease allows go out, so a
release from a private tracker is never described.

Receivers keep one row per mesh, member, torrent, file and track. The player asks for the
delays members agree on for the tracks of the file it plays and suggests the delay of the
track it shows. The largest group of members within AGREE_MS of each other decides, and a tie
between groups suggests nothing. A suggestion is applied only when the viewer accepts it.
"""

import asyncio
import logging
import statistics
from typing import Any, Dict, Iterable, List, Optional

import asyncpg

from app.db.connection import oneConnection
from app.services.languages import normalizeLanguage
from app.services.mesh import insight, records, reports
from app.services.mesh.records import Record

logger = logging.getLogger("kinora.mesh")

KIND = "subtitle.offset"
# Delays of different members this many milliseconds apart or closer agree.
AGREE_MS = 250


def _digestTrack(path: Optional[str]) -> Optional[str]:
    from app.services.mesh.subtitles import fileDigest

    digest = fileDigest(path) if path else None
    return f"d:{digest}" if digest else None


async def trackIdentity(stream: Dict[str, Any]) -> Optional[str]:
    """How a record names a subtitle stream of a probed file, or None when it cannot be named."""
    if stream.get("external"):
        return await asyncio.to_thread(_digestTrack, stream.get("path"))
    index = stream.get("index")
    if isinstance(index, int) and 0 <= index <= 9999:
        return f"s:{index}"
    return None


def offsetBody(infoHash: Optional[str], size: Any, track: Optional[str], language: Any, offsetMs: int):
    """A subtitle.offset body, or None when a part is not one a record allows."""
    if not infoHash or not records.isInfoHash(infoHash.lower()) or not records.isSubtitleTrack(track):
        return None
    if not isinstance(size, int) or not 1 <= size <= records.MAX_FILE_SIZE:
        return None
    if not isinstance(offsetMs, int) or abs(offsetMs) > records.SUBTITLE_OFFSET_MAX_MS:
        return None
    code = normalizeLanguage(language)
    return {
        "info_hash": infoHash.lower(),
        "size": size,
        "track": track,
        "lang": code if records.isLanguage(code) else None,
        "offset": offsetMs,
    }


async def noteOffset(conn, fileId: int, stream: Dict[str, Any], offsetMs: int) -> int:
    """
    Share the delay a profile set for a track of a file. Returns the meshes written. Never raises.
    conn is a connection or the pool.
    """
    try:
        if not await insight.sharingOn(conn, KIND):
            return 0
        from app.services.library_tie_ins import release_files

        release = await release_files.releaseOfFile(conn, fileId)
        if release is None:
            return 0
        body = offsetBody(
            release["info_hash"],
            release.get("file_size"),
            await trackIdentity(stream),
            stream.get("language"),
            int(offsetMs),
        )
        if body is None:
            return 0
        # Publishing writes in a transaction, which needs one connection.
        async with oneConnection(conn) as writer:
            return await insight.publish(writer, await insight.loadIdentity(writer), KIND, body)
    except Exception as e:
        logger.warning(f"Could not share the subtitle delay of file {fileId}. {e}")
        return 0


# Receiving


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    body = record.body
    created, seq, expires = insight.recordTimes(record)
    await conn.execute(
        """
        INSERT INTO mesh_subtitle_offsets
            (mesh_id, author_key, info_hash, file_size, track, language, offset_ms,
             record_created_at, record_seq, expires_at)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
        ON CONFLICT (mesh_id, author_key, info_hash, file_size, track) DO UPDATE SET
            language = EXCLUDED.language, offset_ms = EXCLUDED.offset_ms,
            record_created_at = EXCLUDED.record_created_at, record_seq = EXCLUDED.record_seq,
            expires_at = EXCLUDED.expires_at
        WHERE (mesh_subtitle_offsets.record_created_at, mesh_subtitle_offsets.record_seq)
              < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
        """,
        meshId,
        record.author,
        body["info_hash"],
        body["size"],
        body["track"],
        body["lang"],
        body["offset"],
        created,
        seq,
        expires,
    )


def describe(record: Record, received: bool) -> str:
    body = record.body
    seconds = body["offset"] / 1000
    short = body["info_hash"][:8]
    if received:
        return f"A member set a subtitle delay of {seconds:+.2f} s for a file of torrent {short}"
    return f"Shared a subtitle delay of {seconds:+.2f} s for a file of torrent {short}"


# Lookups


def agree(offsets: List[int]) -> Optional[Dict[str, int]]:
    """The delay the largest group of members within AGREE_MS of each other set, or None on a tie."""
    if not offsets:
        return None
    # Each group holds the positions of the delays from one delay up to AGREE_MS above it.
    groups = [
        {i for i, value in enumerate(offsets) if anchor <= value <= anchor + AGREE_MS}
        for anchor in sorted(set(offsets))
    ]
    groups.sort(key=len, reverse=True)
    top = groups[0]
    if any(len(group) == len(top) and not group & top for group in groups[1:]):
        return None
    return {"offsetMs": int(round(statistics.median(offsets[i] for i in top))), "members": len(top)}


async def suggestions(
    conn: asyncpg.Connection, fileId: int, streams: Iterable[Dict[str, Any]]
) -> Dict[str, Dict[str, int]]:
    """
    The delay members agree on for each subtitle track of a file, by the track key the player
    knows the track by. Empty while the use switch is off or the file's release is unknown.
    """
    from app.services.library_tie_ins import release_files
    from app.services.subtitles import tracks as subtitle_tracks

    settings = await reports.featureSettings(conn)
    if not reports.featureOn(settings, KIND, use=True):
        return {}
    release = await release_files.releaseOfFile(conn, fileId)
    if release is None or not release.get("file_size"):
        return {}
    rows = await conn.fetch(
        f"""
        SELECT DISTINCT ON (r.track, r.author_key) r.track, r.author_key, r.offset_ms
        FROM mesh_subtitle_offsets r {insight.ACTIVE_JOIN}
        WHERE r.info_hash = $1 AND r.file_size = $3 AND {insight.ACTIVE_WHERE}
        ORDER BY r.track, r.author_key, r.record_created_at DESC
        """,
        release["info_hash"],
        settings.get("public_key"),
        release["file_size"],
    )
    if not rows:
        return {}
    byTrack: Dict[str, List[int]] = {}
    for row in rows:
        byTrack.setdefault(row["track"], []).append(int(row["offset_ms"]))
    result: Dict[str, Dict[str, int]] = {}
    for stream in streams:
        if stream.get("type") != "subtitle":
            continue
        key = subtitle_tracks.trackKey(stream)
        identity = await trackIdentity(stream) if key else None
        found = agree(byTrack.get(identity, [])) if identity else None
        if found:
            result[key] = found
    return result
