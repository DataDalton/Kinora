from fastapi import APIRouter, Depends, Query
from typing import List, Dict, Any
import asyncpg

from app.db import get_db
from app.db.listing import containsPattern, escapeLike
from app.api.v1.endpoints.auth import get_current_user
from app.core.permissions import mediaPermission
from app.schemas.user import UserWithPermissions

router = APIRouter()


# Each library the search covers, with the SQL that finds its titles and the media type
# whose view permission it needs. detail tells two results of one name apart, the year of a
# movie, show or anime and the artist of an album.
LIBRARY_QUERIES = (
    (
        "movie",
        "SELECT id, title, poster_path, 'movie' AS media_type, 1 AS type_order,"
        " EXTRACT(YEAR FROM release_date)::int::text AS detail FROM movies WHERE title ILIKE $1",
    ),
    (
        "show",
        "SELECT id, title, poster_path, 'show' AS media_type, 2 AS type_order,"
        " EXTRACT(YEAR FROM COALESCE(first_air_date, release_date))::int::text AS detail"
        " FROM shows WHERE title ILIKE $1",
    ),
    (
        "anime",
        "SELECT id, title, poster_path, 'anime' AS media_type, 3 AS type_order,"
        " COALESCE(season_year, EXTRACT(YEAR FROM release_date)::int)::text AS detail"
        " FROM anime WHERE title ILIKE $1",
    ),
    (
        "artist",
        "SELECT id, name AS title, picture_medium AS poster_path, 'artist' AS media_type, 4 AS type_order,"
        " NULL::text AS detail FROM artists WHERE name ILIKE $1",
    ),
    (
        "album",
        "SELECT id, title, cover_medium AS poster_path, 'album' AS media_type, 5 AS type_order,"
        " artist_name AS detail FROM albums WHERE title ILIKE $1",
    ),
)

# A title without its leading article, so "matrix" is the whole of "The Matrix".
BARE_TITLE = r"regexp_replace(lower(title), '^(the|a|an)\s+', '')"

# How closely a title matches. The whole title comes first, then its start, then the start of
# a later word, then any other place.
MATCH_RANK = f"""
    CASE
        WHEN lower(title) = lower($2) OR {BARE_TITLE} = lower($2) THEN 0
        WHEN title ILIKE $3 OR {BARE_TITLE} ILIKE $3 THEN 1
        WHEN title ILIKE '% ' || $3 THEN 2
        ELSE 3
    END
"""


@router.get("/")
async def searchLibrary(
    query: str = Query(..., min_length=1),
    limit: int = Query(5, ge=1, le=20),
    currentUser: UserWithPermissions = Depends(get_current_user),
    conn: asyncpg.Connection = Depends(get_db),
) -> List[Dict[str, Any]]:
    """
    Search the titles of every library the user may view, closest matches first. Among equally
    close matches the libraries take turns, so one large library never fills the whole answer.
    """
    held = set(currentUser.permissions or [])
    queries = [sql for mediaType, sql in LIBRARY_QUERIES if mediaPermission(mediaType, "view") in held]
    text = query.strip()
    if not queries or not text:
        return []
    results = await conn.fetch(
        f"""
        WITH combined AS ({' UNION ALL '.join(queries)}),
        ranked AS (SELECT *, {MATCH_RANK} AS match_rank FROM combined),
        turns AS (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY media_type, match_rank ORDER BY length(title), title, id
            ) AS turn
            FROM ranked
        )
        SELECT id, title, poster_path, media_type, detail FROM turns
        ORDER BY match_rank, turn, type_order
        LIMIT $4
        """,
        containsPattern(text),
        text,
        f"{escapeLike(text)}%",
        limit,
    )
    return [dict(row) for row in results]
