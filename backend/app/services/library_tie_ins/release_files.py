"""
Which torrent each imported video came from.

The import records the library path of every video it linked with the info hash of its
torrent. File health names the release of a flagged file from it, and the mesh facts about
markers and subtitle delays find the local file a member's fact describes by the torrent's
hash and the file's size, since every holder of a torrent holds its files byte for byte.
"""

from typing import Any, Dict, Iterable, List, Optional

from app.services.hash_blocklist import normalizeHash

# Item types whose videos are recorded. Music albums are left out.
VIDEO_TYPES = ("movie", "show", "anime")


async def noteImported(conn, infoHash: Optional[str], mediaType: str, mediaId: int, paths: Iterable[str]) -> int:
    """Record the torrent of each imported video path. A path imported again takes the newer torrent."""
    infoHash = normalizeHash(infoHash) or (infoHash or "").lower() or None
    unique = sorted({path for path in paths if path})
    if not infoHash or mediaType not in VIDEO_TYPES or not unique:
        return 0
    await conn.executemany(
        """
        INSERT INTO release_files (file_path, info_hash, media_type, media_id) VALUES ($1, $2, $3, $4)
        ON CONFLICT (file_path) DO UPDATE SET
            info_hash = EXCLUDED.info_hash, media_type = EXCLUDED.media_type,
            media_id = EXCLUDED.media_id, created_at = NOW()
        """,
        [(path, infoHash, mediaType, mediaId) for path in unique],
    )
    return len(unique)


async def releaseOfFile(conn, fileId: int) -> Optional[Dict[str, Any]]:
    """
    The release a library file came from, with the file's path, size and item, and the title
    of the download, or None when the import did not record it.
    """
    row = await conn.fetchrow(
        """
        SELECT mf.id AS file_id, mf.file_path, mf.file_size, mf.media_type, mf.media_id, rf.info_hash,
               (SELECT dh.torrent_title FROM download_history dh
                WHERE LOWER(COALESCE(dh.info_hash, dh.torrent_hash)) = rf.info_hash
                ORDER BY dh.id DESC LIMIT 1) AS release_title
        FROM media_files mf JOIN release_files rf ON rf.file_path = mf.file_path
        WHERE mf.id = $1
        """,
        fileId,
    )
    return dict(row) if row else None


async def filesOfRelease(conn, infoHash: str, fileSize: int) -> List[int]:
    """The library files holding the video of a torrent with this size, by media_files id."""
    rows = await conn.fetch(
        """
        SELECT mf.id FROM release_files rf JOIN media_files mf ON mf.file_path = rf.file_path
        WHERE rf.info_hash = $1 AND mf.file_size = $2
        ORDER BY mf.id
        """,
        infoHash.lower(),
        fileSize,
    )
    return [row["id"] for row in rows]
