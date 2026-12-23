"""
Blocklist by torrent info hash.

Title entries in the blocklist stay per item, as before. Hash entries identify one exact
torrent. A torrent that fails validation is blocklisted by hash for every item, because
a torrent carrying an executable or a disguised file is unsafe wherever it is picked.
Every add path checks the hash before handing the torrent to the download client.
"""

import base64
import re
from typing import Optional

from fastapi import HTTPException, status

from app.services import media_types

SCOPE_ITEM = "item"
SCOPE_ALL = "all"

_btihPattern = re.compile(r"xt=urn:btih:([A-Za-z0-9]+)", re.IGNORECASE)


def normalizeHash(value: Optional[str]) -> Optional[str]:
    """A lowercase hex info hash, converting the base32 form magnets sometimes carry."""
    if not value:
        return None
    value = value.strip()
    if re.fullmatch(r"[0-9a-fA-F]{40}", value):
        return value.lower()
    if re.fullmatch(r"[A-Za-z2-7]{32}", value):
        try:
            return base64.b32decode(value.upper()).hex()
        except ValueError:
            return None
    return None


def infoHashFromSource(source: Optional[str]) -> Optional[str]:
    """The info hash inside a magnet link, or None for a .torrent URL."""
    if not source:
        return None
    match = _btihPattern.search(source)
    return normalizeHash(match.group(1)) if match else None


async def isHashBlocked(conn, infoHash: Optional[str], mediaType: Optional[str] = None, mediaId=None) -> bool:
    """True when the hash is blocklisted for every item, or for this item."""
    return await _hashEntry(conn, infoHash, mediaType, mediaId) is not None


async def requireUnblocked(conn, infoHash: Optional[str], mediaType: Optional[str] = None, mediaId=None) -> None:
    """Refuse with 409 and the stored reason when the hash is blocklisted for every item, or for this item."""
    entry = await _hashEntry(conn, infoHash, mediaType, mediaId)
    if entry is None:
        return
    reason = (entry["reason"] or "").strip().rstrip(".")
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="This torrent is on the blocklist" + (f". {reason}" if reason else ""),
    )


async def _hashEntry(conn, infoHash: Optional[str], mediaType: Optional[str], mediaId):
    """The blocklist entry that covers the hash for this item, or None."""
    infoHash = normalizeHash(infoHash)
    if not infoHash:
        return None
    return await conn.fetchrow(
        """
        SELECT reason FROM blocklist
        WHERE info_hash = $1
          AND (scope = 'all' OR (media_type = $2 AND media_id = $3))
        ORDER BY scope = 'all' DESC
        LIMIT 1
        """,
        infoHash,
        media_types.downloadKey(mediaType) or mediaType,
        mediaId,
    )


async def isTitleBlocked(conn, releaseTitle: Optional[str], mediaType: Optional[str], mediaId) -> bool:
    """True when the release title is blocklisted for this item, whatever its letter case."""
    key = media_types.downloadKey(mediaType) or mediaType
    if not releaseTitle or not key or not mediaId:
        return False
    row = await conn.fetchval(
        "SELECT 1 FROM blocklist WHERE media_type = $1 AND media_id = $2 AND lower(release_title) = lower($3) LIMIT 1",
        key,
        mediaId,
        releaseTitle.strip(),
    )
    return row is not None


async def blockHash(conn, infoHash, releaseTitle, reason, mediaType, mediaId, scope=SCOPE_ALL) -> bool:
    """Add a hash entry unless one already covers it. Returns True when a row was added."""
    infoHash = normalizeHash(infoHash)
    if not infoHash:
        return False
    exists = await conn.fetchval(
        "SELECT 1 FROM blocklist WHERE info_hash = $1 AND scope = $2 LIMIT 1",
        infoHash,
        scope,
    )
    if exists:
        return False
    await conn.execute(
        """
        INSERT INTO blocklist (media_type, media_id, release_title, reason, info_hash, scope)
        VALUES ($1, $2, $3, $4, $5, $6)
        """,
        mediaType or media_types.UNMAPPED_KEY,
        mediaId or 0,
        releaseTitle or infoHash,
        reason,
        infoHash,
        scope,
    )
    return True
