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
