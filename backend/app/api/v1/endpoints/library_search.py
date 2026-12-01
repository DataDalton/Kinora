from fastapi import APIRouter, Depends, Query
from typing import List, Dict, Any
import asyncpg

from app.db import get_db
from app.db.listing import containsPattern
from app.api.v1.endpoints.auth import get_current_user
from app.core.permissions import mediaPermission
from app.schemas.user import UserWithPermissions

router = APIRouter()


# Each library the search covers, with the SQL that finds its titles and the media type
# whose view permission it needs.
LIBRARY_QUERIES = (
    ("movie", "SELECT id, title, poster_path, 'movie' AS media_type FROM movies WHERE title ILIKE $1"),
    ("show", "SELECT id, title, poster_path, 'show' AS media_type FROM shows WHERE title ILIKE $1"),
    ("anime", "SELECT id, title, poster_path, 'anime' AS media_type FROM anime WHERE title ILIKE $1"),
    (
        "artist",
        "SELECT id, name AS title, picture_medium AS poster_path, 'artist' AS media_type FROM artists WHERE name ILIKE $1",
    ),
    (
        "album",
        "SELECT id, title, cover_medium AS poster_path, 'album' AS media_type FROM albums WHERE title ILIKE $1",
    ),
)


@router.get("/")
async def searchLibrary(
    query: str = Query(..., min_length=1),
    limit: int = Query(5, ge=1, le=20),
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> List[Dict[str, Any]]:
    """Search the titles of every library the user may view."""
    held = set(currentUser.permissions or [])
    queries = [sql for mediaType, sql in LIBRARY_QUERIES if mediaPermission(mediaType, "view") in held]
    if not queries:
        return []
    results = await conn.fetch(
        f"WITH combined AS ({' UNION ALL '.join(queries)}) SELECT * FROM combined LIMIT $2",
        containsPattern(query),
        limit,
    )
    return [dict(row) for row in results]
