"""Paging bounds and title search patterns shared by the library list endpoints."""

# Highest page a library list accepts. Keeps the row offset far inside the range of a Postgres bigint.
MAX_PAGE = 100_000
# Highest explicit row offset a library list accepts.
MAX_OFFSET = 10_000_000

# Escape character of LIKE and ILIKE patterns, the Postgres default.
LIKE_ESCAPE = "\\"


def escapeLike(text: str) -> str:
    """Text with the LIKE wildcards and the escape character escaped, so each matches itself."""
    return text.replace(LIKE_ESCAPE, LIKE_ESCAPE * 2).replace("%", f"{LIKE_ESCAPE}%").replace("_", f"{LIKE_ESCAPE}_")


def containsPattern(text: str) -> str:
    """An ILIKE pattern matching any value that holds text literally."""
    return f"%{escapeLike(text)}%"


async def matchingItems(conn, mediaType: str, ids: list[int]) -> dict:
    """The ids a library list matches, with the tags among them and which of the ids carry each."""
    tags = await conn.fetch(
        """
        SELECT t.id, t.name, t.color, array_agg(mt.media_id ORDER BY mt.media_id) AS ids
        FROM media_tags mt JOIN tags t ON t.id = mt.tag_id
        WHERE mt.media_type = $1 AND mt.media_id = ANY($2)
        GROUP BY t.id ORDER BY t.name
        """,
        mediaType,
        ids,
    )
    return {"ids": ids, "tags": [dict(tag) for tag in tags]}
