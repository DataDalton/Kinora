"""
Skip markers shared between the members of an invite mesh.

After media analysis finds the intro, recap, credits or preview of a video file, this instance
publishes one media.markers record per mesh with those stretches in milliseconds, when the
share switch is on and the import recorded which torrent the file came from. A record names
the file by the torrent's info hash and the file's size, so it describes the same bytes for
every member holding that torrent. Only markers confident enough to be offered as skip
buttons go out, never ones that came from the mesh. Only releases privacy.outgoingRelease
allows go out, so a release from a private tracker is never described.

Receivers keep one row per mesh, member, torrent and file. For a local file of that torrent
and size, the markers members agree on fill media_markers with source mesh and a confidence
below what local analysis gives, MEMBER_CONFIDENCE for one member and AGREED_CONFIDENCE once
several members agree. A kind local analysis or a person already marked keeps its own marker,
and when local analysis later finds a kind, its marker replaces the mesh one. Two members
that disagree on a kind leave it out.
"""

import json
import logging
import statistics
from typing import Any, Dict, Iterable, List, Optional

import asyncpg

from app.services.mesh import insight, records, reports
from app.services.mesh.records import Record

logger = logging.getLogger("kinora.mesh")

KIND = "media.markers"
SOURCE = "mesh"
# Markers of different members that start and end within this many milliseconds agree.
AGREE_MS = 2000
MEMBER_CONFIDENCE = 0.6
AGREED_CONFIDENCE = 0.7
# Local markers below this confidence are not shared, the same level the player offers a skip at.
SHARE_CONFIDENCE = 0.6
KIND_NAMES = {"intro": "intro", "recap": "recap", "credits": "credits", "preview": "preview"}


def markersBody(infoHash: Optional[str], size: Optional[int], stored: Iterable[Dict[str, Any]]):
    """A media.markers body from a file's stored markers, or None when none may be shared."""
    if not infoHash or not records.isInfoHash(infoHash.lower()) or not isinstance(size, int) or size < 1:
        return None
    candidates = [
        marker
        for marker in stored
        if marker.get("source") != SOURCE
        and marker.get("kind") in records.MARKER_KINDS
        and (marker.get("confidence") or 0) >= SHARE_CONFIDENCE
    ]
    # A marker a person set wins over analysis, then the most confident one.
    candidates.sort(key=lambda m: (m.get("source") != "manual", -(m.get("confidence") or 0)))
    best: Dict[str, Dict[str, Any]] = {}
    for marker in candidates:
        best.setdefault(marker["kind"], marker)
    entries = []
    for kind in records.MARKER_KINDS:
        marker = best.get(kind)
        if marker is None:
            continue
        start = int(round(max(0.0, float(marker["start"])) * 1000))
        end = int(round(float(marker["end"]) * 1000))
        if end > start and end <= records.MARKER_MAX_MS:
            entries.append({"kind": kind, "start": start, "end": end})
    if not entries:
        return None
    return {"info_hash": infoHash.lower(), "size": size, "markers": entries}


async def noteAnalyzed(conn: asyncpg.Connection, fileId: int, identity: Any = None) -> int:
    """Share the markers analysis stored for a file. Returns the meshes written. Never raises."""
    try:
        if not await insight.sharingOn(conn, KIND):
            return 0
        from app.services.library_tie_ins import release_files
        from app.services.media_analysis import store

        release = await release_files.releaseOfFile(conn, fileId)
        if release is None:
            return 0
        body = markersBody(release["info_hash"], release.get("file_size"), await store.markersFor(conn, fileId))
        if body is None:
            return 0
        identity = identity or await insight.loadIdentity(conn)
        return await insight.publish(conn, identity, KIND, body)
    except Exception as e:
        logger.warning(f"Could not share the markers of file {fileId}. {e}")
        return 0


# Receiving


async def applyRecord(conn: asyncpg.Connection, meshId: int, record: Record) -> None:
    body = record.body
    created, seq, expires = insight.recordTimes(record)
    await conn.execute(
        """
        INSERT INTO mesh_marker_facts
            (mesh_id, author_key, info_hash, file_size, markers, record_created_at, record_seq, expires_at)
        VALUES ($1, $2, $3, $4, $5::text::jsonb, $6, $7, $8)
        ON CONFLICT (mesh_id, author_key, info_hash, file_size) DO UPDATE SET
            markers = EXCLUDED.markers, record_created_at = EXCLUDED.record_created_at,
            record_seq = EXCLUDED.record_seq, expires_at = EXCLUDED.expires_at
        WHERE (mesh_marker_facts.record_created_at, mesh_marker_facts.record_seq)
              < (EXCLUDED.record_created_at, EXCLUDED.record_seq)
        """,
        meshId,
        record.author,
        body["info_hash"],
        body["size"],
        json.dumps(body["markers"], separators=(",", ":")),
        created,
        seq,
        expires,
    )
    await fillRelease(conn, body["info_hash"], body["size"])


def describe(record: Record, received: bool) -> str:
    body = record.body
    kinds = ", ".join(KIND_NAMES[m["kind"]] for m in body["markers"])
    short = body["info_hash"][:8]
    if received:
        return f"A member marked the {kinds} of a file of torrent {short}"
    return f"Shared the {kinds} of a file of torrent {short}"


# Lookups


def agree(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    The markers members agree on, one per kind, from entries of {author, kind, start, end} in
    milliseconds. The largest group of members whose starts and ends lie within AGREE_MS of
    one member's decides. A tie between groups leaves the kind out. Times come back in seconds.
    """
    agreed = []
    for kind in records.MARKER_KINDS:
        latest: Dict[str, Dict[str, Any]] = {}
        for entry in entries:
            if entry["kind"] == kind:
                latest[entry["author"]] = entry
        found = list(latest.values())
        if not found:
            continue
        groups = []
        for anchor in found:
            members = [
                e
                for e in found
                if abs(e["start"] - anchor["start"]) <= AGREE_MS and abs(e["end"] - anchor["end"]) <= AGREE_MS
            ]
            groups.append(members)
        groups.sort(key=len, reverse=True)
        top = groups[0]
        topAuthors = {e["author"] for e in top}
        if any(len(g) == len(top) and not {e["author"] for e in g} & topAuthors for g in groups[1:]):
            continue
        start = statistics.median(e["start"] for e in top) / 1000.0
        end = statistics.median(e["end"] for e in top) / 1000.0
        if end <= start:
            continue
        agreed.append(
            {
                "kind": kind,
                "start": start,
                "end": end,
                "confidence": AGREED_CONFIDENCE if len(top) > 1 else MEMBER_CONFIDENCE,
                "members": len(top),
            }
        )
    return agreed


async def agreedFor(conn: asyncpg.Connection, infoHash: str, size: int) -> List[Dict[str, Any]]:
    """The markers other members agree on for one file of a torrent. Empty while the use switch is off."""
    settings = await reports.featureSettings(conn)
    if not reports.featureOn(settings, KIND, use=True):
        return []
    rows = await conn.fetch(
        f"""
        SELECT r.author_key, r.markers
        FROM mesh_marker_facts r {insight.ACTIVE_JOIN}
        WHERE r.info_hash = $1 AND r.file_size = $3 AND {insight.ACTIVE_WHERE}
        ORDER BY r.record_created_at
        """,
        infoHash.lower(),
        settings.get("public_key"),
        size,
    )
    entries = []
    for row in rows:
        markers = row["markers"]
        if isinstance(markers, str):
            markers = json.loads(markers)
        for marker in markers or []:
            entries.append({"author": row["author_key"], **marker})
    return agree(entries)


async def fillFile(conn: asyncpg.Connection, fileId: int, agreed: List[Dict[str, Any]]) -> int:
    """
    Replace a file's mesh markers with the agreed ones, leaving out kinds that have a marker
    from local analysis or a person. Returns the markers written.
    """
    local = {
        row["kind"]
        for row in await conn.fetch(
            "SELECT DISTINCT kind FROM media_markers WHERE media_file_id = $1 AND source <> $2", fileId, SOURCE
        )
    }
    duration = await conn.fetchval("SELECT duration_seconds FROM media_files WHERE id = $1", fileId)
    await conn.execute("DELETE FROM media_markers WHERE media_file_id = $1 AND source = $2", fileId, SOURCE)
    rows = []
    for marker in agreed:
        if marker["kind"] in local:
            continue
        end = min(marker["end"], float(duration)) if duration else marker["end"]
        if end > marker["start"]:
            rows.append((fileId, marker["kind"], marker["start"], end, marker["confidence"], SOURCE))
    if rows:
        await conn.executemany(
            "INSERT INTO media_markers (media_file_id, kind, start_seconds, end_seconds, confidence, source) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            rows,
        )
    return len(rows)


async def fillRelease(conn: asyncpg.Connection, infoHash: str, size: int) -> int:
    """Fill the agreed markers into every local file of a torrent with this size."""
    from app.services.library_tie_ins import release_files

    fileIds = await release_files.filesOfRelease(conn, infoHash, size)
    if not fileIds:
        return 0
    agreed = await agreedFor(conn, infoHash, size)
    written = 0
    for fileId in fileIds:
        written += await fillFile(conn, fileId, agreed)
    return written


async def fillFiles(conn: asyncpg.Connection, fileIds: Iterable[int]) -> int:
    """Fill the agreed markers into the given local files, each by the torrent it came from."""
    from app.services.library_tie_ins import release_files

    written = 0
    for fileId in fileIds:
        release = await release_files.releaseOfFile(conn, fileId)
        if release is None or not release.get("file_size"):
            continue
        written += await fillFile(conn, fileId, await agreedFor(conn, release["info_hash"], release["file_size"]))
    return written
