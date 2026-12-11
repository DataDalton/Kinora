"""
Bookmarks, moments of a movie or episode a viewer profile saved with an optional note.

Each profile keeps its own bookmarks, listed per item in position order for the player and
all together newest first for Watch mode. A profile keeps at most MAX_BOOKMARKS_PER_ITEM on
one item and MAX_BOOKMARKS overall.
"""

from typing import Any, Dict, List, Optional, Tuple

from app.services import watch_progress

MEDIA_TYPES = ("movie", "episode", "anime_episode")
NOTE_MAX_LENGTH = 500
MAX_BOOKMARKS_PER_ITEM = 200
MAX_BOOKMARKS = 5000


class BookmarkRefused(Exception):
    """A bookmark that can't be saved, with the plain reason."""


def cleanNote(note: Optional[str]) -> Optional[str]:
    text = (note or "").strip()
    return text[:NOTE_MAX_LENGTH] or None


def describe(row: Dict[str, Any], details: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    entry = {
        "id": row["id"],
        "mediaType": row["media_type"],
        "mediaId": row["media_id"],
        "position": float(row["position"]),
        "note": row["note"],
        "createdAt": row["created_at"].isoformat() if row.get("created_at") else None,
    }
    if details is not None:
        show = details.get("show")
        entry["title"] = details.get("title")
        entry["showTitle"] = show.get("title") if show else None
        entry["episodeCode"] = f"S{show['seasonNumber']}E{show['episodeNumber']}" if show else None
        entry["imagePath"] = details.get("stillPath") or details.get("backdropPath") or details.get("posterPath")
    return entry


async def itemBookmarks(conn, profileId: int, mediaType: str, mediaId: int) -> List[Dict[str, Any]]:
    rows = await conn.fetch(
        "SELECT * FROM playback_bookmarks WHERE profile_id = $1 AND media_type = $2 AND media_id = $3 "
        "ORDER BY position, id",
        profileId,
        mediaType,
        mediaId,
    )
    return [describe(dict(row)) for row in rows]


async def recentBookmarks(conn, profileId: int, limit: int, offset: int = 0) -> Tuple[List[Dict[str, Any]], bool]:
    """The profile's bookmarks newest first with the title and artwork of their items, and whether more follow."""
    rows = [
        dict(row)
        for row in await conn.fetch(
            "SELECT * FROM playback_bookmarks WHERE profile_id = $1 ORDER BY created_at DESC, id DESC "
            "LIMIT $2 OFFSET $3",
            profileId,
            limit + 1,
            offset,
        )
    ]
    more = len(rows) > limit
    rows = rows[:limit]
    details = await watch_progress._itemDetails(conn, list({(row["media_type"], row["media_id"]) for row in rows}))
    entries = []
    for row in rows:
        found = details.get((row["media_type"], row["media_id"]))
        if found is None:
            continue
        entries.append(describe(row, found))
    return entries, more


async def addBookmark(
    conn, profileId: int, mediaType: str, mediaId: int, position: float, note: Optional[str]
) -> Dict[str, Any]:
    counts = await conn.fetchrow(
        "SELECT count(*) AS total, count(*) FILTER (WHERE media_type = $2 AND media_id = $3) AS item "
        "FROM playback_bookmarks WHERE profile_id = $1",
        profileId,
        mediaType,
        mediaId,
    )
    if counts["item"] >= MAX_BOOKMARKS_PER_ITEM:
        raise BookmarkRefused(f"A profile keeps at most {MAX_BOOKMARKS_PER_ITEM} bookmarks on one title.")
    if counts["total"] >= MAX_BOOKMARKS:
        raise BookmarkRefused(f"A profile keeps at most {MAX_BOOKMARKS} bookmarks. Remove some first.")
    row = await conn.fetchrow(
        "INSERT INTO playback_bookmarks (profile_id, media_type, media_id, position, note) "
        "VALUES ($1, $2, $3, $4, $5) RETURNING *",
        profileId,
        mediaType,
        mediaId,
        max(0.0, float(position)),
        cleanNote(note),
    )
    return describe(dict(row))


async def updateNote(conn, profileId: int, bookmarkId: int, note: Optional[str]) -> Optional[Dict[str, Any]]:
    row = await conn.fetchrow(
        "UPDATE playback_bookmarks SET note = $3 WHERE id = $1 AND profile_id = $2 RETURNING *",
        bookmarkId,
        profileId,
        cleanNote(note),
    )
    return describe(dict(row)) if row else None


async def deleteBookmark(conn, profileId: int, bookmarkId: int) -> bool:
    deleted = await conn.fetchval(
        "DELETE FROM playback_bookmarks WHERE id = $1 AND profile_id = $2 RETURNING id", bookmarkId, profileId
    )
    return deleted is not None
