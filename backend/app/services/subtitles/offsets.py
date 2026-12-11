"""
Subtitle timing offsets per viewer profile, file and track.

A positive offset shows the subtitle later and a negative one earlier. An offset of zero is
stored as no row.
"""

from typing import Dict

# Largest shift in either direction, in milliseconds.
MAX_OFFSET_MS = 10 * 60 * 1000


async def offsetsFor(conn, profileId: int, mediaFileId: int) -> Dict[str, int]:
    """Offsets of one profile for every track of one file, by track key."""
    rows = await conn.fetch(
        "SELECT track_key, offset_ms FROM subtitle_offsets WHERE profile_id = $1 AND media_file_id = $2",
        profileId,
        mediaFileId,
    )
    return {row["track_key"]: int(row["offset_ms"]) for row in rows}


async def saveOffset(conn, profileId: int, mediaFileId: int, trackKey: str, offsetMs: int) -> int:
    """Store an offset, removing the row for zero. Returns the stored offset."""
    if offsetMs == 0:
        await conn.execute(
            "DELETE FROM subtitle_offsets WHERE profile_id = $1 AND media_file_id = $2 AND track_key = $3",
            profileId,
            mediaFileId,
            trackKey,
        )
        return 0
    await conn.execute(
        """
        INSERT INTO subtitle_offsets (profile_id, media_file_id, track_key, offset_ms, updated_at)
        VALUES ($1, $2, $3, $4, now())
        ON CONFLICT (profile_id, media_file_id, track_key)
        DO UPDATE SET offset_ms = EXCLUDED.offset_ms, updated_at = now()
        """,
        profileId,
        mediaFileId,
        trackKey,
        offsetMs,
    )
    return offsetMs
